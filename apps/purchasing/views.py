import csv
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import generate_code, log_action, notify_role
from apps.inventory.models import ItemCategory
from apps.receiving.models import GoodsReceivedNote
from apps.requisitions.models import PurchaseRequisition, PurchaseRequisitionItem

from .models import (
    CanvassBatch,
    CanvassQuote,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    SupplierCategory,
    SupplierInvoice,
)


# ===================== SUPPLIERS & CATEGORIES =====================

@role_required(User.Role.PURCHASING, User.Role.SUPER_ADMIN)
def supplier_list_view(request):
    suppliers = Supplier.objects.prefetch_related('categories').all()
    categories = ItemCategory.objects.filter(is_active=True)
    return render(
        request,
        'purchasing/supplier_list.html',
        {'suppliers': suppliers, 'categories': categories},
    )


@require_POST
@role_required(User.Role.PURCHASING, User.Role.SUPER_ADMIN)
def supplier_create_api(request):
    try:
        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Supplier name is required.'}, status=400)
        if Supplier.objects.filter(name__iexact=name).exists():
            return JsonResponse({'success': False, 'message': 'A supplier with this name already exists.'}, status=400)

        supplier = Supplier.objects.create(
            name=name,
            contact_person=data.get('contact_person', '').strip(),
            contact_number=data.get('contact_number', '').strip(),
            email=data.get('email', '').strip(),
            address=data.get('address', '').strip(),
            business_type=data.get('business_type', 'Appliance Distributor').strip() or 'Appliance Distributor',
            specialty=data.get('specialty', '').strip(),
            created_by=request.user,
        )
        for cat_id in data.get('category_ids', []):
            cat = ItemCategory.objects.filter(id=cat_id).first()
            if cat:
                SupplierCategory.objects.get_or_create(supplier=supplier, category=cat)

        log_action(
            module=SystemActionLog.Module.SUPPLIER,
            action='create_supplier',
            description=f'Added supplier "{supplier.name}".',
            user=request.user,
            record_id=supplier.id,
            record_ref=supplier.name,
        )
        return JsonResponse({'success': True, 'id': supplier.id, 'message': f'Supplier "{supplier.name}" added.'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.PURCHASING, User.Role.SUPER_ADMIN)
def supplier_update_api(request, supplier_id):
    supplier = get_object_or_404(Supplier, id=supplier_id)
    try:
        data = json.loads(request.body)
        supplier.name = data.get('name', supplier.name).strip() or supplier.name
        supplier.contact_person = data.get('contact_person', supplier.contact_person).strip()
        supplier.contact_number = data.get('contact_number', supplier.contact_number).strip()
        supplier.email = data.get('email', supplier.email).strip()
        supplier.address = data.get('address', supplier.address).strip()
        supplier.business_type = data.get('business_type', supplier.business_type).strip()
        supplier.specialty = data.get('specialty', supplier.specialty).strip()
        supplier.save()

        if 'category_ids' in data:
            SupplierCategory.objects.filter(supplier=supplier).delete()
            for cat_id in data['category_ids']:
                cat = ItemCategory.objects.filter(id=cat_id).first()
                if cat:
                    SupplierCategory.objects.get_or_create(supplier=supplier, category=cat)

        log_action(
            module=SystemActionLog.Module.SUPPLIER,
            action='update_supplier',
            description=f'Updated supplier "{supplier.name}".',
            user=request.user,
            record_id=supplier.id,
            record_ref=supplier.name,
        )
        return JsonResponse({'success': True, 'message': f'Updated supplier "{supplier.name}".'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.PURCHASING, User.Role.SUPER_ADMIN)
def supplier_toggle_api(request, supplier_id):
    supplier = get_object_or_404(Supplier, id=supplier_id)
    supplier.is_active = not supplier.is_active
    supplier.save(update_fields=['is_active'])
    state = 'active' if supplier.is_active else 'inactive'
    log_action(
        module=SystemActionLog.Module.SUPPLIER,
        action='toggle_supplier',
        description=f'Set supplier "{supplier.name}" to {state}.',
        user=request.user,
        record_id=supplier.id,
        record_ref=supplier.name,
        new_status=state,
    )
    return JsonResponse({'success': True, 'message': f'Supplier "{supplier.name}" is now {state}.'})


# ===================== CANVASSING (RFQ) =====================

@role_required(User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def canvass_list_view(request):
    batches = CanvassBatch.objects.select_related('requisition', 'created_by', 'approved_by').prefetch_related(
        'invited_suppliers', 'quotes'
    )
    ready_prs = PurchaseRequisition.objects.filter(status=PurchaseRequisition.Status.SUBMITTED)
    return render(
        request,
        'purchasing/canvass_list.html',
        {'batches': batches, 'ready_prs': ready_prs},
    )


@require_POST
@role_required(User.Role.PURCHASING)
@transaction.atomic
def canvass_create_api(request, pr_id):
    pr = get_object_or_404(PurchaseRequisition, id=pr_id)
    if pr.status not in (PurchaseRequisition.Status.SUBMITTED, PurchaseRequisition.Status.REJECTED):
        return JsonResponse({'success': False, 'message': 'This requisition is not available for new canvassing.'}, status=400)

    code = generate_code('RFQ', CanvassBatch, 'code')
    batch = CanvassBatch.objects.create(
        code=code,
        requisition=pr,
        status=CanvassBatch.Status.OPEN,
        created_by=request.user,
    )

    prev = pr.status
    pr.status = PurchaseRequisition.Status.CANVASSING
    pr.save(update_fields=['status', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.CANVASS,
        action='create_canvass',
        description=f'Started Supplier Canvassing {batch.code} for {pr.code}.',
        user=request.user,
        record_id=batch.id,
        record_ref=batch.code,
        previous_status=prev,
        new_status=pr.status,
    )
    return JsonResponse({'success': True, 'id': batch.id, 'code': batch.code, 'message': f'Created Canvass Batch {batch.code}.'})


def _build_canvass_matrix(batch):
    items = list(batch.requisition.items.select_related('inventory_item', 'category').all())
    suppliers = list(batch.invited_suppliers.all())
    quote_map = {
        (q.requisition_item_id, q.supplier_id): q
        for q in batch.quotes.select_related('supplier', 'requisition_item').all()
    }
    rows = []
    for item in items:
        item_quotes = []
        lowest = None
        for sup in suppliers:
            q = quote_map.get((item.id, sup.id))
            if q and (lowest is None or q.unit_price < lowest):
                lowest = q.unit_price
            item_quotes.append({'supplier': sup, 'quote': q})
        rows.append({'item': item, 'quotes': item_quotes, 'lowest_price': lowest})
    return items, suppliers, rows


@role_required(User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def canvass_detail_view(request, batch_id):
    batch = get_object_or_404(
        CanvassBatch.objects.select_related('requisition', 'created_by', 'approved_by'),
        id=batch_id,
    )
    items, invited, rows = _build_canvass_matrix(batch)
    available_suppliers = Supplier.objects.filter(is_active=True).exclude(id__in=[s.id for s in invited])
    return render(
        request,
        'purchasing/canvass_detail.html',
        {
            'batch': batch,
            'items': items,
            'invited_suppliers': invited,
            'rows': rows,
            'available_suppliers': available_suppliers,
        },
    )


@require_POST
@role_required(User.Role.PURCHASING)
def canvass_add_supplier_api(request, batch_id):
    batch = get_object_or_404(CanvassBatch, id=batch_id)
    if batch.status not in (CanvassBatch.Status.OPEN, CanvassBatch.Status.REJECTED):
        return JsonResponse({'success': False, 'message': 'Canvass batch is locked.'}, status=400)
    data = json.loads(request.body)
    supplier = get_object_or_404(Supplier, id=data.get('supplier_id'), is_active=True)
    batch.invited_suppliers.add(supplier)
    return JsonResponse({'success': True, 'message': f'Added {supplier.name} to {batch.code}.'})


@require_POST
@role_required(User.Role.PURCHASING)
def canvass_save_quote_api(request, batch_id):
    batch = get_object_or_404(CanvassBatch, id=batch_id)
    if batch.status not in (CanvassBatch.Status.OPEN, CanvassBatch.Status.REJECTED):
        return JsonResponse({'success': False, 'message': 'Cannot modify quotes once submitted for approval.'}, status=400)
    try:
        data = json.loads(request.body)
        req_item = get_object_or_404(PurchaseRequisitionItem, id=data.get('requisition_item_id'), requisition=batch.requisition)
        supplier = get_object_or_404(Supplier, id=data.get('supplier_id'))
        unit_price = Decimal(str(data.get('unit_price')))
        lead_time = max(1, int(data.get('lead_time_days') or 7))
        if unit_price <= 0:
            return JsonResponse({'success': False, 'message': 'Unit price must be greater than zero.'}, status=400)

        batch.invited_suppliers.add(supplier)
        CanvassQuote.objects.update_or_create(
            canvass_batch=batch,
            requisition_item=req_item,
            supplier=supplier,
            defaults={
                'unit_price': unit_price,
                'lead_time_days': lead_time,
                'notes': data.get('notes', '').strip(),
            },
        )
        return JsonResponse({'success': True, 'message': f'Saved quote from {supplier.name} (₱{unit_price:,.2f}).'})
    except (InvalidOperation, ValueError):
        return JsonResponse({'success': False, 'message': 'Invalid price or lead time.'}, status=400)


@require_POST
@role_required(User.Role.PURCHASING)
@transaction.atomic
def canvass_submit_api(request, batch_id):
    batch = get_object_or_404(CanvassBatch, id=batch_id)
    if batch.status not in (CanvassBatch.Status.OPEN, CanvassBatch.Status.REJECTED):
        return JsonResponse({'success': False, 'message': 'Batch is already submitted or approved.'}, status=400)

    req_items = list(batch.requisition.items.all())
    missing = [i.item_name for i in req_items if not batch.quotes.filter(requisition_item=i).exists()]
    if missing:
        return JsonResponse(
            {'success': False, 'message': f'Every item needs at least one supplier quote. Missing: {", ".join(missing)}'},
            status=400,
        )

    prev = batch.status
    batch.status = CanvassBatch.Status.PENDING_APPROVAL
    batch.save(update_fields=['status', 'updated_at'])

    pr = batch.requisition
    pr.status = PurchaseRequisition.Status.PENDING_APPROVAL
    pr.save(update_fields=['status', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.CANVASS,
        action='submit_for_approval',
        description=f'Submitted {batch.code} ({pr.code}) with supplier quotes to Top Management for consolidated approval.',
        user=request.user,
        record_id=batch.id,
        record_ref=batch.code,
        previous_status=prev,
        new_status=batch.status,
    )
    notify_role(
        role=User.Role.TOP_MANAGEMENT,
        module=SystemActionLog.Module.CANVASS,
        message=f'Consolidated Approval Needed: {batch.code} for {pr.code} ({pr.title}) is ready with supplier quotes.',
        level=Notification.Level.URGENT,
        record_ref=batch.code,
        link_url=f'/purchasing/approvals/{batch.id}/',
    )
    return JsonResponse({'success': True, 'message': f'{batch.code} submitted to Top Management for approval.'})


# ===================== CONSOLIDATED TOP MANAGEMENT APPROVAL =====================

@role_required(User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def approval_queue_view(request):
    pending = CanvassBatch.objects.filter(
        status=CanvassBatch.Status.PENDING_APPROVAL
    ).select_related('requisition', 'requisition__requested_by', 'created_by')
    history = CanvassBatch.objects.filter(
        status__in=[CanvassBatch.Status.APPROVED, CanvassBatch.Status.REJECTED]
    ).select_related('requisition', 'approved_by')[:20]
    return render(
        request,
        'purchasing/approval_queue.html',
        {'pending': pending, 'history': history},
    )


@role_required(User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def approval_detail_view(request, batch_id):
    batch = get_object_or_404(
        CanvassBatch.objects.select_related('requisition', 'requisition__requested_by', 'created_by', 'approved_by'),
        id=batch_id,
    )
    items, invited, rows = _build_canvass_matrix(batch)
    return render(
        request,
        'purchasing/approval_detail.html',
        {'batch': batch, 'items': items, 'invited_suppliers': invited, 'rows': rows},
    )


@require_POST
@role_required(User.Role.TOP_MANAGEMENT)
@transaction.atomic
def approval_approve_api(request, batch_id):
    """Consolidated single-step approval: approves PR + selected winning supplier quotes and auto-generates POs."""
    batch = get_object_or_404(CanvassBatch, id=batch_id)
    if batch.status != CanvassBatch.Status.PENDING_APPROVAL:
        return JsonResponse({'success': False, 'message': 'This canvass batch is not pending approval.'}, status=400)

    data = json.loads(request.body)
    selections = data.get('selections', {})  # { str(req_item_id): quote_id }
    decision_notes = data.get('decision_notes', '').strip()

    req_items = list(batch.requisition.items.all())
    by_supplier = defaultdict(list)

    batch.quotes.update(is_selected=False)

    for item in req_items:
        quote_id = selections.get(str(item.id)) or selections.get(item.id)
        if not quote_id:
            return JsonResponse(
                {'success': False, 'message': f'Please select a winning supplier quote for "{item.item_name}".'},
                status=400,
            )
        quote = get_object_or_404(CanvassQuote, id=quote_id, canvass_batch=batch, requisition_item=item)
        quote.is_selected = True
        quote.save(update_fields=['is_selected'])
        by_supplier[quote.supplier].append((item, quote))

    created_pos = []
    for supplier, pairs in by_supplier.items():
        po_code = generate_code('PO', PurchaseOrder, 'code')
        po = PurchaseOrder.objects.create(
            code=po_code,
            canvass_batch=batch,
            requisition=batch.requisition,
            supplier=supplier,
            status=PurchaseOrder.Status.DRAFT,
            approved_by=request.user,
            remarks=decision_notes,
        )
        for item, quote in pairs:
            PurchaseOrderItem.objects.create(
                purchase_order=po,
                requisition_item=item,
                inventory_item=item.inventory_item,
                item_name=item.item_name,
                brand=item.brand,
                model_number=item.model_number,
                unit_of_measure=item.unit_of_measure,
                quantity_ordered=item.quantity,
                unit_price=quote.unit_price,
            )
        created_pos.append(po)

    prev = batch.status
    batch.status = CanvassBatch.Status.APPROVED
    batch.approved_by = request.user
    batch.approved_at = timezone.now()
    batch.decision_notes = decision_notes
    batch.save()

    pr = batch.requisition
    pr.status = PurchaseRequisition.Status.APPROVED
    pr.save(update_fields=['status', 'updated_at'])

    po_codes = ', '.join(p.code for p in created_pos)
    log_action(
        module=SystemActionLog.Module.PO,
        action='approve_canvass_and_generate_po',
        description=f'Top Management approved {batch.code} ({pr.code}) and generated {len(created_pos)} PO(s): {po_codes}.',
        user=request.user,
        record_id=batch.id,
        record_ref=batch.code,
        previous_status=prev,
        new_status=batch.status,
    )
    notify_role(
        role=User.Role.PURCHASING,
        module=SystemActionLog.Module.PO,
        message=f'{batch.code} approved! {len(created_pos)} Purchase Order(s) generated ({po_codes}) and ready to issue.',
        level=Notification.Level.SUCCESS,
        record_ref=po_codes,
        link_url='/purchasing/orders/',
    )
    notify_role(
        role=User.Role.INVENTORY,
        module=SystemActionLog.Module.REQUISITION,
        message=f'Your Requisition {pr.code} was approved by Top Management ({po_codes}).',
        level=Notification.Level.SUCCESS,
        record_ref=pr.code,
        link_url=f'/requisitions/{pr.id}/',
    )
    return JsonResponse({
        'success': True,
        'message': f'Approved! Generated {len(created_pos)} PO(s): {po_codes}.',
        'po_codes': [p.code for p in created_pos],
    })


@require_POST
@role_required(User.Role.TOP_MANAGEMENT)
@transaction.atomic
def approval_reject_api(request, batch_id):
    batch = get_object_or_404(CanvassBatch, id=batch_id)
    if batch.status != CanvassBatch.Status.PENDING_APPROVAL:
        return JsonResponse({'success': False, 'message': 'This canvass batch is not pending approval.'}, status=400)

    data = json.loads(request.body)
    notes = data.get('decision_notes', '').strip()
    if not notes:
        return JsonResponse({'success': False, 'message': 'Provide rejection / revision remarks.'}, status=400)

    prev = batch.status
    batch.status = CanvassBatch.Status.REJECTED
    batch.approved_by = request.user
    batch.approved_at = timezone.now()
    batch.decision_notes = notes
    batch.save()

    pr = batch.requisition
    pr.status = PurchaseRequisition.Status.CANVASSING
    pr.save(update_fields=['status', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.CANVASS,
        action='reject_canvass',
        description=f'Top Management rejected {batch.code} for revision: {notes}',
        user=request.user,
        record_id=batch.id,
        record_ref=batch.code,
        previous_status=prev,
        new_status=batch.status,
    )
    notify_role(
        role=User.Role.PURCHASING,
        module=SystemActionLog.Module.CANVASS,
        message=f'{batch.code} was returned by Management for quote revision: {notes}',
        level=Notification.Level.WARNING,
        record_ref=batch.code,
        link_url=f'/purchasing/canvass/{batch.id}/',
    )
    return JsonResponse({'success': True, 'message': f'{batch.code} returned to Purchasing for revision.'})


# ===================== PURCHASE ORDERS =====================

@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def po_list_view(request):
    status_filter = request.GET.get('status', '').strip()
    pos = PurchaseOrder.objects.select_related('supplier', 'requisition', 'approved_by').prefetch_related('items')
    if status_filter:
        pos = pos.filter(status=status_filter)
    return render(
        request,
        'purchasing/po_list.html',
        {'orders': pos, 'status_choices': PurchaseOrder.Status.choices, 'status_filter': status_filter},
    )


@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def po_detail_view(request, po_id):
    po = get_object_or_404(
        PurchaseOrder.objects.select_related('supplier', 'requisition', 'canvass_batch', 'approved_by', 'issued_by').prefetch_related(
            'items', 'deliveries__grn'
        ),
        id=po_id,
    )
    return render(request, 'purchasing/po_detail.html', {'po': po})


@require_POST
@role_required(User.Role.PURCHASING)
def po_update_status_api(request, po_id):
    po = get_object_or_404(PurchaseOrder, id=po_id)
    data = json.loads(request.body)
    new_status = data.get('status')
    expected_date = data.get('expected_delivery_date') or None

    allowed_transitions = {
        PurchaseOrder.Status.DRAFT: [PurchaseOrder.Status.ORDERED, PurchaseOrder.Status.CANCELLED],
        PurchaseOrder.Status.ORDERED: [PurchaseOrder.Status.IN_TRANSIT, PurchaseOrder.Status.CANCELLED],
        PurchaseOrder.Status.IN_TRANSIT: [PurchaseOrder.Status.IN_TRANSIT],
    }
    if new_status not in allowed_transitions.get(po.status, []):
        return JsonResponse(
            {'success': False, 'message': f'Cannot move PO from {po.get_status_display()} to {new_status}.'},
            status=400,
        )

    prev = po.status
    po.status = new_status
    if expected_date:
        po.expected_delivery_date = expected_date
    if new_status == PurchaseOrder.Status.ORDERED and not po.ordered_at:
        po.ordered_at = timezone.now()
        po.issued_by = request.user
    po.save()

    log_action(
        module=SystemActionLog.Module.PO,
        action='update_po_status',
        description=f'Updated {po.code} ({po.supplier.name}) from {prev} to {new_status}.',
        user=request.user,
        record_id=po.id,
        record_ref=po.code,
        previous_status=prev,
        new_status=new_status,
    )
    if new_status in (PurchaseOrder.Status.ORDERED, PurchaseOrder.Status.IN_TRANSIT):
        notify_role(
            role=User.Role.INVENTORY,
            module=SystemActionLog.Module.PO,
            message=f'Incoming PO {po.code} from {po.supplier.name} is now {po.get_status_display()} (ETA: {po.expected_delivery_date or "TBD"}).',
            level=Notification.Level.INFO,
            record_ref=po.code,
            link_url=f'/receiving/inspect/{po.id}/',
        )
    return JsonResponse({'success': True, 'message': f'{po.code} updated to {po.get_status_display()}.'})


# ===================== SUPPLIER EMAIL DISPATCH (RFQ & PO) =====================

@require_POST
@role_required(User.Role.PURCHASING)
def canvass_email_suppliers_api(request, batch_id):
    batch = get_object_or_404(
        CanvassBatch.objects.select_related('requisition').prefetch_related('invited_suppliers', 'requisition__items'),
        id=batch_id,
    )
    suppliers_with_email = [s for s in batch.invited_suppliers.all() if s.email]
    if not suppliers_with_email:
        return JsonResponse({'success': False, 'message': 'None of the invited suppliers have an email address on file.'}, status=400)

    lines = '\n'.join(
        f"  - {i.quantity} {i.unit_of_measure} x {i.item_name} ({i.brand} {i.model_number}) {i.specifications}".strip()
        for i in batch.requisition.items.all()
    )
    sent_count = 0
    for sup in suppliers_with_email:
        body = (
            f"Dear {sup.contact_person or sup.name},\n\n"
            f"CebApp Center invites you to submit a quotation for Request for Quotation {batch.code} "
            f"(Ref: {batch.requisition.code} — {batch.requisition.title}):\n\n"
            f"{lines}\n\n"
            f"Please reply with your best unit prices, lead time (in days), and warranty terms.\n\n"
            f"Thank you,\nPurchasing Department — CebApp Center"
        )
        send_mail(
            subject=f"Request for Quotation: {batch.code} — CebApp Center",
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[sup.email],
            fail_silently=False,
        )
        sent_count += 1

    log_action(
        module=SystemActionLog.Module.CANVASS,
        action='email_rfq_suppliers',
        description=f'Sent RFQ {batch.code} email to {sent_count} supplier(s).',
        user=request.user,
        record_id=batch.id,
        record_ref=batch.code,
    )
    mode = 'SMTP' if 'smtp' in settings.EMAIL_BACKEND else 'Dev Console'
    return JsonResponse({'success': True, 'sent_count': sent_count, 'message': f'Dispatched RFQ {batch.code} to {sent_count} supplier(s) ({mode}).'})


@require_POST
@role_required(User.Role.PURCHASING)
def po_email_supplier_api(request, po_id):
    po = get_object_or_404(
        PurchaseOrder.objects.select_related('supplier', 'requisition').prefetch_related('items'),
        id=po_id,
    )
    if not po.supplier.email:
        return JsonResponse({'success': False, 'message': f'{po.supplier.name} has no email address configured.'}, status=400)

    lines = '\n'.join(
        f"  - {i.quantity_ordered} {i.unit_of_measure} x {i.item_name} ({i.brand} {i.model_number}) @ PHP {i.unit_price:,.2f} = PHP {i.line_total:,.2f}"
        for i in po.items.all()
    )
    body = (
        f"Dear {po.supplier.contact_person or po.supplier.name},\n\n"
        f"Please find Official Purchase Order {po.code} from CebApp Center:\n\n"
        f"{lines}\n\n"
        f"GRAND TOTAL: PHP {po.total_amount:,.2f}\n"
        f"Expected Delivery Date: {po.expected_delivery_date or 'To be confirmed'}\n\n"
        f"Please include your signed Delivery Receipt (DR) upon delivery.\n\n"
        f"Regards,\nPurchasing Department — CebApp Center"
    )
    send_mail(
        subject=f"Purchase Order {po.code} — CebApp Center",
        message=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[po.supplier.email],
        fail_silently=False,
    )
    log_action(
        module=SystemActionLog.Module.PO,
        action='email_po_supplier',
        description=f'Emailed official Purchase Order {po.code} to {po.supplier.name} ({po.supplier.email}).',
        user=request.user,
        record_id=po.id,
        record_ref=po.code,
    )
    mode = 'SMTP' if 'smtp' in settings.EMAIL_BACKEND else 'Dev Console'
    return JsonResponse({'success': True, 'message': f'Sent PO {po.code} to {po.supplier.email} ({mode}).'})


# ===================== PO CSV EXPORT =====================

@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def export_po_csv(request):
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = f'attachment; filename="cebapp_purchase_orders_{timezone.localdate()}.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'PO Number', 'PR Code', 'Supplier', 'Status', 'Total Amount (PHP)',
        'Ordered Qty', 'Received Qty', 'Fulfillment %', 'Expected Delivery', 'Approved By', 'Created At',
    ])
    for po in PurchaseOrder.objects.select_related('supplier', 'requisition', 'approved_by').prefetch_related('items'):
        writer.writerow([
            po.code, po.requisition.code, po.supplier.name, po.get_status_display(),
            f'{po.total_amount:.2f}', po.total_ordered_qty, po.total_received_qty, f'{po.fulfillment_pct}%',
            po.expected_delivery_date.isoformat() if po.expected_delivery_date else '',
            po.approved_by.full_name if po.approved_by else '',
            timezone.localtime(po.created_at).strftime('%Y-%m-%d %H:%M'),
        ])
    return response


# ===================== SUPPLIER INVOICING & THREE-WAY MATCHING =====================

@role_required(User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def invoice_list_view(request):
    invoices = SupplierInvoice.objects.select_related('supplier', 'purchase_order', 'grn', 'recorded_by', 'approved_by').all()
    eligible_pos = PurchaseOrder.objects.exclude(
        status__in=[PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.CANCELLED]
    ).select_related('supplier').prefetch_related('items')

    po_map = {}
    for po in eligible_pos:
        received_val = sum((i.unit_price * i.quantity_received for i in po.items.all()), Decimal('0.00'))
        po_map[str(po.id)] = {
            'po_amount': float(po.total_amount),
            'received_amount': float(received_val),
        }

    total_billed = sum((inv.invoice_amount for inv in invoices), Decimal('0.00'))
    total_outstanding = sum((inv.balance_due for inv in invoices), Decimal('0.00'))
    stats = {
        'total_billed': total_billed,
        'total_outstanding': total_outstanding,
        'matched_count': invoices.filter(match_status=SupplierInvoice.MatchStatus.MATCHED).count(),
        'variance_count': invoices.filter(match_status=SupplierInvoice.MatchStatus.VARIANCE).count(),
    }

    return render(
        request,
        'purchasing/invoice_list.html',
        {
            'invoices': invoices,
            'eligible_pos': eligible_pos,
            'po_map_json': json.dumps(po_map),
            'stats': stats,
            'today_iso': timezone.localdate().isoformat(),
        },
    )


@require_POST
@role_required(User.Role.PURCHASING)
@transaction.atomic
def invoice_create_api(request):
    try:
        po = get_object_or_404(PurchaseOrder.objects.select_related('supplier').prefetch_related('items', 'deliveries__grn'), id=request.POST.get('purchase_order_id'))
        inv_num = (request.POST.get('invoice_number') or '').strip()
        inv_amount = Decimal(str(request.POST.get('invoice_amount') or '0'))
        inv_date_str = request.POST.get('invoice_date') or timezone.localdate().isoformat()
        due_date_str = request.POST.get('due_date') or ''

        if not inv_num or inv_amount <= 0:
            return JsonResponse({'success': False, 'message': 'Invoice number and positive amount are required.'}, status=400)
        if SupplierInvoice.objects.filter(supplier=po.supplier, invoice_number__iexact=inv_num).exists():
            return JsonResponse({'success': False, 'message': f'Invoice {inv_num} already recorded for {po.supplier.name}.'}, status=400)

        latest_grn = GoodsReceivedNote.objects.filter(delivery__purchase_order=po).order_by('-created_at').first()

        inv = SupplierInvoice(
            invoice_number=inv_num,
            purchase_order=po,
            supplier=po.supplier,
            grn=latest_grn,
            invoice_amount=inv_amount,
            invoice_date=timezone.datetime.strptime(inv_date_str, '%Y-%m-%d').date(),
            due_date=timezone.datetime.strptime(due_date_str, '%Y-%m-%d').date() if due_date_str else None,
            invoice_file=request.FILES.get('invoice_file'),
            notes=(request.POST.get('notes') or '').strip(),
            recorded_by=request.user,
        )
        inv.evaluate_three_way_match()
        inv.save()

        log_action(
            module=SystemActionLog.Module.INVOICE,
            action='record_supplier_invoice',
            description=f'Recorded Invoice {inv.invoice_number} for {po.code} (₱{inv.invoice_amount:,.2f}) — {inv.get_match_status_display()}.',
            user=request.user,
            record_id=inv.id,
            record_ref=inv.invoice_number,
            new_status=inv.match_status,
        )
        notify_role(
            role=User.Role.TOP_MANAGEMENT,
            module=SystemActionLog.Module.INVOICE,
            message=f'Supplier Invoice {inv.invoice_number} ({po.supplier.name}, ₱{inv.invoice_amount:,.2f}) — {inv.get_match_status_display()}.',
            level=Notification.Level.WARNING if inv.match_status == SupplierInvoice.MatchStatus.VARIANCE else Notification.Level.INFO,
            record_ref=inv.invoice_number,
            link_url='/purchasing/invoices/',
        )
        return JsonResponse({
            'success': True,
            'id': inv.id,
            'match_status': inv.match_status,
            'message': f'Recorded {inv.invoice_number} ({inv.get_match_status_display()}).',
        })
    except (InvalidOperation, ValueError) as exc:
        return JsonResponse({'success': False, 'message': f'Invalid invoice input: {exc}'}, status=400)


@require_POST
@role_required(User.Role.TOP_MANAGEMENT)
@transaction.atomic
def invoice_record_payment_api(request, invoice_id):
    inv = get_object_or_404(SupplierInvoice.objects.select_for_update(), id=invoice_id)
    try:
        data = json.loads(request.body)
        paid = Decimal(str(data.get('amount_paid') or '0'))
        ref = (data.get('payment_reference') or '').strip()
        if paid <= 0 or not ref:
            return JsonResponse({'success': False, 'message': 'Payment amount (> 0) and reference are required.'}, status=400)

        prev = inv.payment_status
        inv.amount_paid = min(inv.invoice_amount, inv.amount_paid + paid)
        inv.payment_reference = ref
        inv.approved_by = request.user
        if inv.amount_paid >= inv.invoice_amount:
            inv.payment_status = SupplierInvoice.PaymentStatus.PAID
            inv.paid_at = timezone.now()
        else:
            inv.payment_status = SupplierInvoice.PaymentStatus.PARTIAL
        inv.save()

        log_action(
            module=SystemActionLog.Module.INVOICE,
            action='record_invoice_payment',
            description=f'Recorded payment of ₱{paid:,.2f} (Ref: {ref}) for Invoice {inv.invoice_number}. Status: {inv.get_payment_status_display()}.',
            user=request.user,
            record_id=inv.id,
            record_ref=inv.invoice_number,
            previous_status=prev,
            new_status=inv.payment_status,
        )
        notify_role(
            role=User.Role.PURCHASING,
            module=SystemActionLog.Module.INVOICE,
            message=f'Top Management recorded payment (Ref: {ref}) on Invoice {inv.invoice_number} — now {inv.get_payment_status_display()}.',
            level=Notification.Level.SUCCESS,
            record_ref=inv.invoice_number,
            link_url='/purchasing/invoices/',
        )
        return JsonResponse({
            'success': True,
            'payment_status': inv.payment_status,
            'message': f'Payment recorded for {inv.invoice_number} ({inv.get_payment_status_display()}).',
        })
    except (InvalidOperation, ValueError):
        return JsonResponse({'success': False, 'message': 'Invalid payment amount.'}, status=400)
