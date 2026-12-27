import json
from decimal import Decimal

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import generate_code, log_action, notify_role
from apps.inventory.models import InventoryItem, StockMovement
from apps.inventory.views import _generate_sku
from apps.purchasing.models import PurchaseOrder, PurchaseOrderItem
from apps.requisitions.models import PurchaseRequisition

from .models import Delivery, DeliveryItem, GoodsReceivedNote, ReturnCase, ReturnItem


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def delivery_list_view(request):
    incoming_pos = PurchaseOrder.objects.filter(
        status__in=[
            PurchaseOrder.Status.ORDERED,
            PurchaseOrder.Status.IN_TRANSIT,
            PurchaseOrder.Status.PARTIALLY_RECEIVED,
        ]
    ).select_related('supplier', 'requisition').prefetch_related('items')

    recent_deliveries = Delivery.objects.select_related(
        'purchase_order', 'purchase_order__supplier', 'received_by', 'grn'
    ).prefetch_related('items')[:30]

    return render(
        request,
        'receiving/delivery_list.html',
        {'incoming_pos': incoming_pos, 'recent_deliveries': recent_deliveries},
    )


@role_required(User.Role.INVENTORY)
def inspect_po_view(request, po_id):
    po = get_object_or_404(
        PurchaseOrder.objects.select_related('supplier', 'requisition').prefetch_related('items__inventory_item'),
        id=po_id,
    )
    return render(request, 'receiving/inspect_po.html', {'po': po})


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def inspect_po_submit_api(request, po_id):
    """
    Option A Atomic Receiving & Direct Stock-In:
    1. Validates mandatory Supplier DR number (and optional uploaded DR scan/photo).
    2. Records Accepted vs Rejected qty per PO line item.
    3. Generates Goods Received Note (GRN / Receiving Memo).
    4. Atomically posts Stock-In to InventoryItem + immutable StockMovement ledger.
    5. Auto-creates ReturnCase for any rejected items & fires 3-way discrepancy alerts to Purchasing + Management.
    6. Updates PO (and PR) status to Partially Received or Completed.
    """
    po = get_object_or_404(PurchaseOrder.objects.select_for_update(), id=po_id)
    if po.status not in (
        PurchaseOrder.Status.ORDERED,
        PurchaseOrder.Status.IN_TRANSIT,
        PurchaseOrder.Status.PARTIALLY_RECEIVED,
    ):
        return JsonResponse({'success': False, 'message': f'PO {po.code} is not open for receiving.'}, status=400)

    dr_number = (request.POST.get('supplier_dr_number') or '').strip()
    if not dr_number:
        return JsonResponse({'success': False, 'message': 'Supplier Delivery Receipt (DR) number is required for audit control.'}, status=400)

    remarks = (request.POST.get('remarks') or '').strip()
    dr_file = request.FILES.get('dr_document')
    try:
        items_payload = json.loads(request.POST.get('items', '[]'))
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid items payload.'}, status=400)

    if not items_payload:
        return JsonResponse({'success': False, 'message': 'No delivery items provided.'}, status=400)

    total_accepted = 0
    total_rejected = 0
    validated_rows = []

    for row in items_payload:
        po_item = get_object_or_404(PurchaseOrderItem.objects.select_for_update(), id=row.get('po_item_id'), purchase_order=po)
        qty_acc = max(0, int(row.get('qty_accepted') or 0))
        qty_rej = max(0, int(row.get('qty_rejected') or 0))
        qty_del = qty_acc + qty_rej
        if qty_del == 0:
            continue
        if qty_acc > po_item.quantity_remaining:
            return JsonResponse(
                {'success': False, 'message': f'Accepted qty ({qty_acc}) exceeds remaining balance ({po_item.quantity_remaining}) for {po_item.item_name}.'},
                status=400,
            )
        reason = (row.get('rejection_reason') or '').strip()
        if qty_rej > 0 and not reason:
            return JsonResponse(
                {'success': False, 'message': f'Provide a rejection reason for {po_item.item_name}.'},
                status=400,
            )
        total_accepted += qty_acc
        total_rejected += qty_rej
        validated_rows.append((po_item, qty_del, qty_acc, qty_rej, reason))

    if not validated_rows:
        return JsonResponse({'success': False, 'message': 'Enter at least one accepted or rejected quantity.'}, status=400)

    delivery_code = generate_code('DEL', Delivery, 'code')
    delivery = Delivery.objects.create(
        code=delivery_code,
        purchase_order=po,
        supplier_dr_number=dr_number,
        dr_document=dr_file,
        remarks=remarks,
        received_by=request.user,
    )

    rejected_rows = []
    for po_item, qty_del, qty_acc, qty_rej, reason in validated_rows:
        DeliveryItem.objects.create(
            delivery=delivery,
            po_item=po_item,
            qty_delivered=qty_del,
            qty_accepted=qty_acc,
            qty_rejected=qty_rej,
            rejection_reason=reason,
        )
        if qty_rej > 0:
            rejected_rows.append((po_item, qty_rej, reason))

        # Direct Stock-In for accepted items
        if qty_acc > 0:
            po_item.quantity_received += qty_acc
            po_item.save(update_fields=['quantity_received'])

            inv_item = po_item.inventory_item
            if inv_item is None:
                inv_item = InventoryItem.objects.filter(
                    name__iexact=po_item.item_name,
                    brand__iexact=po_item.brand,
                    model_number__iexact=po_item.model_number,
                ).first()
            if inv_item is None:
                category = po_item.requisition_item.category if po_item.requisition_item else None
                inv_item = InventoryItem.objects.create(
                    sku=_generate_sku(),
                    name=po_item.item_name,
                    brand=po_item.brand,
                    model_number=po_item.model_number,
                    unit_of_measure=po_item.unit_of_measure,
                    category=category,
                    current_stock=0,
                    cost_price=po_item.unit_price,
                    selling_price=(po_item.unit_price * Decimal('1.15')).quantize(Decimal('0.01')),
                )
            po_item.inventory_item = inv_item
            po_item.save(update_fields=['inventory_item'])

            inv_item = InventoryItem.objects.select_for_update().get(id=inv_item.id)
            inv_item.current_stock += qty_acc
            if po_item.unit_price > 0:
                inv_item.cost_price = po_item.unit_price
            inv_item.save(update_fields=['current_stock', 'cost_price', 'updated_at'])

    # Evaluate overall PO completion & discrepancy
    all_po_items = list(po.items.all())
    all_fulfilled = all(i.quantity_received >= i.quantity_ordered for i in all_po_items)
    has_discrepancy = total_rejected > 0 or not all_fulfilled

    if total_accepted == 0 and total_rejected > 0:
        delivery.status = Delivery.Status.REJECTED
        grn_type = GoodsReceivedNote.Type.REJECTED
    elif all_fulfilled and total_rejected == 0:
        delivery.status = Delivery.Status.ACCEPTED
        grn_type = GoodsReceivedNote.Type.COMPLETE
    else:
        delivery.status = Delivery.Status.PARTIAL
        grn_type = GoodsReceivedNote.Type.PARTIAL

    delivery.has_discrepancy = has_discrepancy
    delivery.save(update_fields=['status', 'has_discrepancy'])

    grn_code = generate_code('GRN', GoodsReceivedNote, 'code')
    grn = GoodsReceivedNote.objects.create(
        code=grn_code,
        delivery=delivery,
        grn_type=grn_type,
        stocked_in=total_accepted > 0,
        remarks=remarks,
        issued_by=request.user,
    )

    # Write immutable StockMovement entries linked to GRN
    for po_item, qty_del, qty_acc, qty_rej, reason in validated_rows:
        if qty_acc > 0 and po_item.inventory_item:
            po_item.inventory_item.refresh_from_db()
            StockMovement.objects.create(
                reference_code=grn.code,
                item=po_item.inventory_item,
                movement_type=StockMovement.MovementType.STOCK_IN,
                reason=StockMovement.IssuanceReason.RECEIVING,
                qty_in=qty_acc,
                balance_after=po_item.inventory_item.current_stock,
                unit_cost=po_item.unit_price,
                recipient_label=po.supplier.name,
                notes=f'Direct Stock-In from {po.code} / DR #{dr_number}',
                performed_by=request.user,
            )

    # Update PO & parent PR statuses
    prev_po_status = po.status
    po.status = PurchaseOrder.Status.COMPLETED if all_fulfilled else PurchaseOrder.Status.PARTIALLY_RECEIVED
    po.save(update_fields=['status', 'updated_at'])

    pr = po.requisition
    if pr.purchase_orders.exists() and not pr.purchase_orders.exclude(status=PurchaseOrder.Status.COMPLETED).exists():
        pr.status = PurchaseRequisition.Status.COMPLETED
        pr.save(update_fields=['status', 'updated_at'])

    # Auto-create ReturnCase if any items were rejected
    return_case = None
    if rejected_rows:
        ret_code = generate_code('RET', ReturnCase, 'code')
        return_case = ReturnCase.objects.create(
            code=ret_code,
            delivery=delivery,
            purchase_order=po,
            supplier=po.supplier,
            status=ReturnCase.Status.OPEN,
            reason='; '.join(f'{pi.item_name} ({qty}): {rsn}' for pi, qty, rsn in rejected_rows),
            initiated_by=request.user,
        )
        for pi, qty_rej, rsn in rejected_rows:
            ReturnItem.objects.create(
                return_case=return_case,
                po_item=pi,
                item_name=pi.item_name,
                quantity=qty_rej,
                detail=rsn,
            )
        log_action(
            module=SystemActionLog.Module.RETURN,
            action='auto_open_return',
            description=f'Opened Return Case {return_case.code} for {total_rejected} rejected unit(s) on {po.code}.',
            user=request.user,
            record_id=return_case.id,
            record_ref=return_case.code,
            new_status=return_case.status,
        )

    log_action(
        module=SystemActionLog.Module.RECEIVING,
        action='receive_and_stock_in',
        description=f'Issued {grn.code} for {po.code} (DR #{dr_number}): Accepted {total_accepted}, Rejected {total_rejected}. Direct Stock-In posted.',
        user=request.user,
        record_id=grn.id,
        record_ref=grn.code,
        previous_status=prev_po_status,
        new_status=po.status,
    )

    # Built-in Control #2: Automated 3-Way Discrepancy Alerts to Purchasing + Management
    if has_discrepancy:
        alert_msg = (
            f'Receiving Discrepancy on {po.code} ({grn.code}): '
            f'{total_accepted} accepted, {total_rejected} rejected (PO now {po.get_status_display()}).'
        )
        for target_role in (User.Role.PURCHASING, User.Role.TOP_MANAGEMENT):
            notify_role(
                role=target_role,
                module=SystemActionLog.Module.RECEIVING,
                message=alert_msg,
                level=Notification.Level.WARNING,
                record_ref=grn.code,
                link_url=f'/receiving/grn/{grn.id}/',
            )
    else:
        notify_role(
            role=User.Role.TOP_MANAGEMENT,
            module=SystemActionLog.Module.RECEIVING,
            message=f'{po.code} fully received ({grn.code}, {total_accepted} unit(s)) and stocked into Inventory.',
            level=Notification.Level.SUCCESS,
            record_ref=grn.code,
            link_url=f'/receiving/grn/{grn.id}/',
        )

    return JsonResponse({
        'success': True,
        'grn_id': grn.id,
        'grn_code': grn.code,
        'return_code': return_case.code if return_case else None,
        'message': f'Issued {grn.code}: {total_accepted} unit(s) stocked in' + (f', {total_rejected} rejected ({return_case.code}).' if return_case else '.'),
    })


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def grn_list_view(request):
    grns = GoodsReceivedNote.objects.select_related(
        'delivery', 'delivery__purchase_order', 'delivery__purchase_order__supplier', 'issued_by'
    ).prefetch_related('delivery__items')
    return render(request, 'receiving/grn_list.html', {'grns': grns})


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def grn_detail_view(request, grn_id):
    grn = get_object_or_404(
        GoodsReceivedNote.objects.select_related(
            'delivery', 'delivery__purchase_order', 'delivery__purchase_order__supplier', 'issued_by'
        ).prefetch_related('delivery__items__po_item'),
        id=grn_id,
    )
    return render(request, 'receiving/grn_detail.html', {'grn': grn})


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def return_list_view(request):
    returns = ReturnCase.objects.select_related('supplier', 'purchase_order', 'delivery', 'initiated_by').prefetch_related('items')
    return render(
        request,
        'receiving/return_list.html',
        {'returns': returns, 'status_choices': ReturnCase.Status.choices},
    )


@require_POST
@role_required(User.Role.PURCHASING, User.Role.INVENTORY)
def return_update_api(request, return_id):
    rc = get_object_or_404(ReturnCase, id=return_id)
    data = json.loads(request.body)
    new_status = data.get('status', rc.status)
    if new_status not in dict(ReturnCase.Status.choices):
        return JsonResponse({'success': False, 'message': 'Invalid return status.'}, status=400)

    prev = rc.status
    rc.status = new_status
    rc.resolution_notes = data.get('resolution_notes', rc.resolution_notes).strip()
    rc.save(update_fields=['status', 'resolution_notes', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.RETURN,
        action='update_return',
        description=f'Updated Return Case {rc.code} from {prev} to {new_status}.',
        user=request.user,
        record_id=rc.id,
        record_ref=rc.code,
        previous_status=prev,
        new_status=new_status,
    )
    return JsonResponse({'success': True, 'message': f'Return Case {rc.code} updated to {rc.get_status_display()}.'})
