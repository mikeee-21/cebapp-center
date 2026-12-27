import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import generate_code, log_action, notify_role
from apps.inventory.models import InventoryItem, ItemCategory, StockMovement

from .models import ItemRequest, ItemRequestLine, PurchaseRequisition, PurchaseRequisitionItem


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def pr_list_view(request):
    status_filter = request.GET.get('status', '').strip()
    prs = PurchaseRequisition.objects.select_related('requested_by', 'requesting_department').prefetch_related('items')
    if status_filter:
        prs = prs.filter(status=status_filter)

    return render(
        request,
        'requisitions/pr_list.html',
        {
            'requisitions': prs,
            'status_choices': PurchaseRequisition.Status.choices,
            'status_filter': status_filter,
        },
    )


@role_required(User.Role.INVENTORY)
def pr_create_view(request):
    inventory_items = InventoryItem.objects.filter(is_active=True).select_related('category')
    categories = ItemCategory.objects.filter(is_active=True)

    prefill_items = []
    if request.GET.get('low_stock') == '1':
        low_qs = inventory_items.filter(current_stock__lte=F('reorder_level'))
        for i in low_qs:
            prefill_items.append({
                'inventory_item_id': i.id,
                'category_id': i.category_id or '',
                'item_name': i.name,
                'brand': i.brand,
                'model_number': i.model_number,
                'unit_of_measure': i.unit_of_measure,
                'quantity': i.suggested_reorder_qty,
                'specifications': f'Low stock replenishment (Current: {i.current_stock}, Reorder level: {i.reorder_level})',
            })

    catalog_json = json.dumps([
        {
            'id': i.id,
            'sku': i.sku,
            'name': i.name,
            'brand': i.brand,
            'model_number': i.model_number,
            'category_id': i.category_id or '',
            'unit_of_measure': i.unit_of_measure,
            'current_stock': i.current_stock,
            'reorder_level': i.reorder_level,
            'suggested_qty': i.suggested_reorder_qty,
        }
        for i in inventory_items
    ])

    return render(
        request,
        'requisitions/pr_create.html',
        {
            'categories': categories,
            'catalog_json': catalog_json,
            'prefill_json': json.dumps(prefill_items),
        },
    )


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def pr_create_api(request):
    try:
        data = json.loads(request.body)
        title = data.get('title', '').strip() or 'Merchandise Stock Replenishment'
        items = data.get('items', [])
        if not items:
            return JsonResponse({'success': False, 'message': 'Add at least one item to the requisition.'}, status=400)

        code = generate_code('PR', PurchaseRequisition, 'code')
        pr = PurchaseRequisition.objects.create(
            code=code,
            title=title,
            priority=data.get('priority', PurchaseRequisition.Priority.NORMAL),
            needed_by_date=data.get('needed_by_date') or None,
            remarks=data.get('remarks', '').strip(),
            status=PurchaseRequisition.Status.SUBMITTED,
            requested_by=request.user,
            requesting_department=request.user.department,
        )

        created_count = 0
        for row in items:
            name = (row.get('item_name') or '').strip()
            qty = int(row.get('quantity') or 0)
            if not name or qty <= 0:
                continue
            inv_item = InventoryItem.objects.filter(id=row.get('inventory_item_id')).first() if row.get('inventory_item_id') else None
            cat = ItemCategory.objects.filter(id=row.get('category_id')).first() if row.get('category_id') else (inv_item.category if inv_item else None)
            PurchaseRequisitionItem.objects.create(
                requisition=pr,
                inventory_item=inv_item,
                category=cat,
                item_name=name,
                brand=(row.get('brand') or '').strip(),
                model_number=(row.get('model_number') or '').strip(),
                unit_of_measure=(row.get('unit_of_measure') or 'unit').strip() or 'unit',
                quantity=qty,
                specifications=(row.get('specifications') or '').strip(),
            )
            created_count += 1

        if created_count == 0:
            raise ValueError('No valid items provided (each item needs a name and quantity > 0).')

        log_action(
            module=SystemActionLog.Module.REQUISITION,
            action='create_pr',
            description=f'Submitted {pr.code} ({pr.title}) with {created_count} line item(s) to Purchasing.',
            user=request.user,
            record_id=pr.id,
            record_ref=pr.code,
            new_status=pr.status,
        )
        notify_role(
            role=User.Role.PURCHASING,
            module=SystemActionLog.Module.REQUISITION,
            message=f'New Purchase Requisition {pr.code} ({pr.title}) with {created_count} item(s) ready for canvassing.',
            level=Notification.Level.URGENT if pr.priority == PurchaseRequisition.Priority.URGENT else Notification.Level.INFO,
            record_ref=pr.code,
            link_url=f'/requisitions/{pr.id}/',
        )
        return JsonResponse({'success': True, 'id': pr.id, 'code': pr.code, 'message': f'Requisition {pr.code} submitted to Purchasing.'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def pr_detail_view(request, pr_id):
    pr = get_object_or_404(
        PurchaseRequisition.objects.select_related('requested_by', 'requesting_department').prefetch_related(
            'items__inventory_item', 'items__category', 'canvass_batches', 'purchase_orders__supplier'
        ),
        id=pr_id,
    )
    return render(request, 'requisitions/pr_detail.html', {'pr': pr})


@require_POST
@role_required(User.Role.PURCHASING)
def pr_return_api(request, pr_id):
    """Purchasing returns a PR to Inventory for clarification before canvassing."""
    pr = get_object_or_404(PurchaseRequisition, id=pr_id)
    if pr.status != PurchaseRequisition.Status.SUBMITTED:
        return JsonResponse({'success': False, 'message': 'Only newly submitted requisitions can be returned.'}, status=400)

    data = json.loads(request.body)
    reason = data.get('reason', '').strip()
    if not reason:
        return JsonResponse({'success': False, 'message': 'Please provide a reason for returning this PR.'}, status=400)

    prev = pr.status
    pr.status = PurchaseRequisition.Status.RETURNED
    pr.return_reason = reason
    pr.save(update_fields=['status', 'return_reason', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.REQUISITION,
        action='return_pr',
        description=f'Purchasing returned {pr.code} to Inventory: {reason}',
        user=request.user,
        record_id=pr.id,
        record_ref=pr.code,
        previous_status=prev,
        new_status=pr.status,
    )
    notify_role(
        role=User.Role.INVENTORY,
        module=SystemActionLog.Module.REQUISITION,
        message=f'Requisition {pr.code} was returned by Purchasing for revision: {reason}',
        level=Notification.Level.WARNING,
        record_ref=pr.code,
        link_url=f'/requisitions/{pr.id}/',
    )
    return JsonResponse({'success': True, 'message': f'{pr.code} returned to Inventory.'})


@require_POST
@role_required(User.Role.INVENTORY)
def pr_resubmit_api(request, pr_id):
    """Inventory revises remarks/quantities and resubmits a returned PR."""
    pr = get_object_or_404(PurchaseRequisition, id=pr_id)
    if pr.status != PurchaseRequisition.Status.RETURNED:
        return JsonResponse({'success': False, 'message': 'Only returned requisitions can be resubmitted.'}, status=400)

    data = json.loads(request.body)
    prev = pr.status
    pr.remarks = data.get('remarks', pr.remarks).strip()
    for item_update in data.get('items', []):
        item = pr.items.filter(id=item_update.get('id')).first()
        if item:
            qty = int(item_update.get('quantity') or item.quantity)
            if qty > 0:
                item.quantity = qty
            item.specifications = item_update.get('specifications', item.specifications).strip()
            item.save()

    pr.status = PurchaseRequisition.Status.SUBMITTED
    pr.return_reason = ''
    pr.save(update_fields=['remarks', 'status', 'return_reason', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.REQUISITION,
        action='resubmit_pr',
        description=f'Inventory revised and resubmitted {pr.code} to Purchasing.',
        user=request.user,
        record_id=pr.id,
        record_ref=pr.code,
        previous_status=prev,
        new_status=pr.status,
    )
    notify_role(
        role=User.Role.PURCHASING,
        module=SystemActionLog.Module.REQUISITION,
        message=f'Requisition {pr.code} has been revised and resubmitted by Inventory.',
        level=Notification.Level.INFO,
        record_ref=pr.code,
        link_url=f'/requisitions/{pr.id}/',
    )
    return JsonResponse({'success': True, 'message': f'{pr.code} resubmitted to Purchasing.'})


# ===================== INTERNAL ITEM REQUESTS (ANY DEPT -> INVENTORY) =====================

@login_required
def item_request_list_view(request):
    status_filter = request.GET.get('status', '').strip()
    qs = ItemRequest.objects.select_related(
        'requested_by', 'requesting_department', 'handled_by', 'linked_pr'
    ).prefetch_related('items__inventory_item')

    # Inventory, Top Management, and Super Admin see all; Purchasing sees own requests
    if request.user.role == User.Role.PURCHASING:
        qs = qs.filter(requested_by=request.user)

    if status_filter:
        qs = qs.filter(status=status_filter)

    return render(
        request,
        'requisitions/item_request_list.html',
        {
            'item_requests': qs,
            'status_choices': ItemRequest.Status.choices,
            'status_filter': status_filter,
        },
    )


@login_required
def item_request_create_view(request):
    inventory_items = InventoryItem.objects.filter(is_active=True).select_related('category')
    categories = ItemCategory.objects.filter(is_active=True)

    catalog_json = json.dumps([
        {
            'id': i.id,
            'sku': i.sku,
            'name': i.name,
            'brand': i.brand,
            'model_number': i.model_number,
            'category_id': i.category_id or '',
            'unit_of_measure': i.unit_of_measure,
            'current_stock': i.current_stock,
        }
        for i in inventory_items
    ])
    return render(
        request,
        'requisitions/item_request_create.html',
        {'categories': categories, 'catalog_json': catalog_json},
    )


@require_POST
@login_required
@transaction.atomic
def item_request_create_api(request):
    """Any authenticated department submits an Internal Item Request. Does NOT deduct stock yet."""
    try:
        data = json.loads(request.body)
        purpose = data.get('purpose', '').strip() or 'Departmental Item Request'
        items = data.get('items', [])
        if not items:
            return JsonResponse({'success': False, 'message': 'Add at least one item to request.'}, status=400)

        code = generate_code('REQ', ItemRequest, 'code')
        item_req = ItemRequest.objects.create(
            code=code,
            purpose=purpose,
            priority=data.get('priority', ItemRequest.Priority.NORMAL),
            remarks=data.get('remarks', '').strip(),
            status=ItemRequest.Status.PENDING,
            requested_by=request.user,
            requesting_department=request.user.department,
        )

        created_count = 0
        for row in items:
            name = (row.get('item_name') or '').strip()
            qty = int(row.get('quantity') or 0)
            if not name or qty <= 0:
                continue
            inv_item = (
                InventoryItem.objects.filter(id=row.get('inventory_item_id'), is_active=True).first()
                if row.get('inventory_item_id')
                else None
            )
            cat = (
                ItemCategory.objects.filter(id=row.get('category_id')).first()
                if row.get('category_id')
                else (inv_item.category if inv_item else None)
            )
            ItemRequestLine.objects.create(
                item_request=item_req,
                inventory_item=inv_item,
                category=cat,
                item_name=name,
                brand=(row.get('brand') or (inv_item.brand if inv_item else '')).strip(),
                model_number=(row.get('model_number') or (inv_item.model_number if inv_item else '')).strip(),
                unit_of_measure=(row.get('unit_of_measure') or (inv_item.unit_of_measure if inv_item else 'unit')).strip() or 'unit',
                quantity_requested=qty,
                notes=(row.get('notes') or '').strip(),
            )
            created_count += 1

        if created_count == 0:
            raise ValueError('No valid line items provided.')

        dept_name = request.user.department.name if request.user.department else request.user.get_role_display()
        log_action(
            module=SystemActionLog.Module.REQUISITION,
            action='create_item_request',
            description=f'{request.user.full_name} ({dept_name}) submitted Internal Item Request {item_req.code} ({purpose}) with {created_count} item(s).',
            user=request.user,
            record_id=item_req.id,
            record_ref=item_req.code,
            new_status=item_req.status,
        )
        notify_role(
            role=User.Role.INVENTORY,
            module=SystemActionLog.Module.REQUISITION,
            message=f'New Internal Item Request {item_req.code} from {request.user.full_name} ({dept_name}) — {purpose}.',
            level=Notification.Level.URGENT if item_req.priority == ItemRequest.Priority.URGENT else Notification.Level.INFO,
            record_ref=item_req.code,
            link_url=f'/requisitions/internal/{item_req.id}/',
        )
        return JsonResponse({
            'success': True,
            'id': item_req.id,
            'code': item_req.code,
            'message': f'Request {item_req.code} sent to Inventory for fulfillment.',
        })
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@login_required
def item_request_detail_view(request, req_id):
    item_req = get_object_or_404(
        ItemRequest.objects.select_related(
            'requested_by', 'requesting_department', 'handled_by', 'linked_pr'
        ).prefetch_related('items__inventory_item', 'items__category'),
        id=req_id,
    )
    if (
        request.user.role == User.Role.PURCHASING
        and item_req.requested_by_id != request.user.id
    ):
        raise PermissionDenied('You can only view your own internal item requests.')
    return render(request, 'requisitions/item_request_detail.html', {'item_req': item_req})


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def item_request_issue_api(request, req_id):
    """Inventory Officer physically releases available stock -> deducts inventory & logs immutable StockMovement."""
    item_req = get_object_or_404(ItemRequest.objects.select_for_update(), id=req_id)
    if item_req.status in (ItemRequest.Status.ISSUED, ItemRequest.Status.DECLINED):
        return JsonResponse({'success': False, 'message': 'This request is already closed.'}, status=400)

    data = json.loads(request.body) if request.body else {}
    notes = (data.get('decision_notes') or '').strip()

    issued_total = 0
    recipient_dept = item_req.requesting_department.name if item_req.requesting_department else ''
    recipient_label = f"{item_req.requested_by.full_name if item_req.requested_by else 'Internal'}" + (
        f" ({recipient_dept})" if recipient_dept else ''
    )

    for line in item_req.items.select_related('inventory_item').all():
        remaining = line.quantity_remaining
        if remaining <= 0 or not line.inventory_item:
            continue
        inv_item = InventoryItem.objects.select_for_update().get(id=line.inventory_item_id)
        to_issue = min(remaining, inv_item.current_stock)
        if to_issue <= 0:
            continue

        inv_item.current_stock -= to_issue
        inv_item.save(update_fields=['current_stock', 'updated_at'])

        line.quantity_issued += to_issue
        line.save(update_fields=['quantity_issued'])
        issued_total += to_issue

        StockMovement.objects.create(
            reference_code=item_req.code,
            item=inv_item,
            movement_type=StockMovement.MovementType.STOCK_OUT,
            reason=StockMovement.IssuanceReason.INTERNAL_USE,
            qty_out=to_issue,
            balance_after=inv_item.current_stock,
            unit_cost=inv_item.cost_price,
            recipient_label=recipient_label,
            notes=f'Issued for {item_req.code} ({item_req.purpose}). {notes}'.strip(),
            performed_by=request.user,
        )

        if inv_item.current_stock <= inv_item.reorder_level:
            notify_role(
                role=User.Role.INVENTORY,
                module=SystemActionLog.Module.INVENTORY,
                message=f'Low stock alert: {inv_item.name} ({inv_item.sku}) dropped to {inv_item.current_stock} after issuing {item_req.code}.',
                level=Notification.Level.WARNING,
                record_ref=inv_item.sku,
                link_url='/inventory/',
            )

    if issued_total == 0:
        return JsonResponse(
            {'success': False, 'message': 'No in-stock items available to issue right now. Convert shortfall to a Purchase Requisition instead.'},
            status=400,
        )

    prev = item_req.status
    all_fulfilled = all(l.quantity_remaining == 0 for l in item_req.items.all())
    item_req.status = ItemRequest.Status.ISSUED if all_fulfilled else ItemRequest.Status.PARTIALLY_ISSUED
    item_req.handled_by = request.user
    if notes:
        item_req.decision_notes = notes
    item_req.save(update_fields=['status', 'handled_by', 'decision_notes', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.INVENTORY,
        action='issue_internal_request',
        description=f'Issued {issued_total} unit(s) for {item_req.code} to {recipient_label}. Status: {item_req.get_status_display()}.',
        user=request.user,
        record_id=item_req.id,
        record_ref=item_req.code,
        previous_status=prev,
        new_status=item_req.status,
    )
    if item_req.requested_by:
        Notification.objects.create(
            module=SystemActionLog.Module.REQUISITION,
            record_ref=item_req.code,
            link_url=f'/requisitions/internal/{item_req.id}/',
            message=f'Inventory issued {issued_total} unit(s) for your request {item_req.code} ({item_req.purpose}).',
            level=Notification.Level.SUCCESS,
            recipient=item_req.requested_by,
            recipient_role=item_req.requested_by.role,
        )

    return JsonResponse({
        'success': True,
        'issued_total': issued_total,
        'status': item_req.status,
        'message': f'Issued {issued_total} unit(s) and deducted from Inventory ({item_req.get_status_display()}).',
    })


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def item_request_convert_pr_api(request, req_id):
    """Converts out-of-stock / shortfall lines on an Internal Item Request into a Purchase Requisition for Purchasing."""
    item_req = get_object_or_404(ItemRequest.objects.select_for_update(), id=req_id)
    if item_req.linked_pr_id:
        return JsonResponse(
            {'success': False, 'message': f'Already converted to {item_req.linked_pr.code}.'},
            status=400,
        )

    shortfall_lines = [l for l in item_req.items.select_related('inventory_item', 'category').all() if l.shortfall_qty > 0]
    if not shortfall_lines:
        return JsonResponse(
            {'success': False, 'message': 'All requested items are currently in stock — issue directly instead of purchasing.'},
            status=400,
        )

    pr_code = generate_code('PR', PurchaseRequisition, 'code')
    pr = PurchaseRequisition.objects.create(
        code=pr_code,
        title=f'Procurement for {item_req.code}: {item_req.purpose}',
        priority=item_req.priority,
        status=PurchaseRequisition.Status.SUBMITTED,
        remarks=f'Converted from Internal Item Request {item_req.code} (Requested by {item_req.requested_by.full_name if item_req.requested_by else "Internal"}).',
        requested_by=request.user,
        requesting_department=item_req.requesting_department or request.user.department,
    )

    for line in shortfall_lines:
        PurchaseRequisitionItem.objects.create(
            requisition=pr,
            inventory_item=line.inventory_item,
            category=line.category,
            item_name=line.item_name,
            brand=line.brand,
            model_number=line.model_number,
            unit_of_measure=line.unit_of_measure,
            quantity=line.shortfall_qty,
            specifications=line.notes or f'Shortfall from {item_req.code} (Stock: {line.live_stock}, Needed: {line.quantity_remaining})',
        )

    prev = item_req.status
    item_req.linked_pr = pr
    item_req.status = ItemRequest.Status.IN_PROCUREMENT
    item_req.handled_by = request.user
    item_req.save(update_fields=['linked_pr', 'status', 'handled_by', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.REQUISITION,
        action='convert_item_request_to_pr',
        description=f'Converted shortfall on {item_req.code} into Purchase Requisition {pr.code} ({len(shortfall_lines)} item(s)).',
        user=request.user,
        record_id=pr.id,
        record_ref=pr.code,
        previous_status=prev,
        new_status=item_req.status,
    )
    notify_role(
        role=User.Role.PURCHASING,
        module=SystemActionLog.Module.REQUISITION,
        message=f'New PR {pr.code} converted from Internal Request {item_req.code} ({len(shortfall_lines)} out-of-stock item(s)).',
        level=Notification.Level.URGENT if pr.priority == PurchaseRequisition.Priority.URGENT else Notification.Level.INFO,
        record_ref=pr.code,
        link_url=f'/requisitions/{pr.id}/',
    )
    return JsonResponse({
        'success': True,
        'pr_id': pr.id,
        'pr_code': pr.code,
        'message': f'Created {pr.code} for out-of-stock items and routed to Purchasing.',
    })


@require_POST
@role_required(User.Role.INVENTORY)
def item_request_decline_api(request, req_id):
    item_req = get_object_or_404(ItemRequest, id=req_id)
    if item_req.status in (ItemRequest.Status.ISSUED, ItemRequest.Status.DECLINED):
        return JsonResponse({'success': False, 'message': 'This request is already closed.'}, status=400)

    data = json.loads(request.body)
    notes = (data.get('decision_notes') or '').strip()
    if not notes:
        return JsonResponse({'success': False, 'message': 'Provide a reason for declining this request.'}, status=400)

    prev = item_req.status
    item_req.status = ItemRequest.Status.DECLINED
    item_req.handled_by = request.user
    item_req.decision_notes = notes
    item_req.save(update_fields=['status', 'handled_by', 'decision_notes', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.REQUISITION,
        action='decline_item_request',
        description=f'Inventory declined Internal Item Request {item_req.code}: {notes}',
        user=request.user,
        record_id=item_req.id,
        record_ref=item_req.code,
        previous_status=prev,
        new_status=item_req.status,
    )
    if item_req.requested_by:
        Notification.objects.create(
            module=SystemActionLog.Module.REQUISITION,
            record_ref=item_req.code,
            link_url=f'/requisitions/internal/{item_req.id}/',
            message=f'Your Internal Item Request {item_req.code} was declined by Inventory: {notes}',
            level=Notification.Level.WARNING,
            recipient=item_req.requested_by,
            recipient_role=item_req.requested_by.role,
        )
    return JsonResponse({'success': True, 'message': f'Request {item_req.code} declined.'})
