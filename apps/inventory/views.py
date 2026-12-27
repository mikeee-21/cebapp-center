import csv
import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import generate_code, log_action, notify_role
from apps.purchasing.models import Supplier
from apps.receiving.models import GoodsReceivedNote

from .models import ApplianceUnit, InventoryItem, ItemCategory, StockAdjustment, StockMovement


def _generate_sku():
    today = timezone.localdate()
    prefix = f"{today.year}-{today.isocalendar()[1]:02d}-INV-"
    last = (
        InventoryItem.objects.filter(sku__startswith=prefix)
        .order_by('-sku')
        .values_list('sku', flat=True)
        .first()
    )
    seq = 1
    if last:
        try:
            seq = int(last.split('-')[-1]) + 1
        except (ValueError, IndexError):
            seq = InventoryItem.objects.filter(sku__startswith=prefix).count() + 1
    return f"{prefix}{seq:02d}"


@role_required(User.Role.INVENTORY, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def item_list_view(request):
    q = request.GET.get('q', '').strip()
    category_id = request.GET.get('category', '').strip()
    stock_filter = request.GET.get('stock', '').strip()

    items = InventoryItem.objects.filter(is_active=True).select_related('category')
    if q:
        items = items.filter(
            Q(sku__icontains=q)
            | Q(name__icontains=q)
            | Q(brand__icontains=q)
            | Q(model_number__icontains=q)
        )
    if category_id:
        items = items.filter(category_id=category_id)
    if stock_filter == 'low':
        items = items.filter(current_stock__gt=0, current_stock__lte=F('reorder_level'))
    elif stock_filter == 'out':
        items = items.filter(current_stock=0)
    elif stock_filter == 'over':
        items = items.filter(current_stock__gte=F('max_stock_level'))
    elif stock_filter == 'normal':
        items = items.filter(current_stock__gt=F('reorder_level'), current_stock__lt=F('max_stock_level'))

    all_active = InventoryItem.objects.filter(is_active=True)
    summary = {
        'total': all_active.count(),
        'low': all_active.filter(current_stock__gt=0, current_stock__lte=F('reorder_level')).count(),
        'out': all_active.filter(current_stock=0).count(),
        'total_units': all_active.aggregate(s=Sum('current_stock'))['s'] or 0,
    }

    return render(
        request,
        'inventory/item_list.html',
        {
            'items': items,
            'categories': ItemCategory.objects.filter(is_active=True),
            'summary': summary,
            'q': q,
            'category_id': category_id,
            'stock_filter': stock_filter,
        },
    )


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def item_create_api(request):
    try:
        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Item name is required.'}, status=400)

        sku = (data.get('sku') or '').strip() or _generate_sku()
        if InventoryItem.objects.filter(sku__iexact=sku).exists():
            return JsonResponse({'success': False, 'message': f'SKU {sku} already exists.'}, status=400)

        initial_stock = max(0, int(data.get('current_stock') or 0))
        reorder_level = max(0, int(data.get('reorder_level') or 5))
        max_stock_level = max(reorder_level + 1, int(data.get('max_stock_level') or 50))
        cost_price = Decimal(str(data.get('cost_price') or '0'))
        selling_price = Decimal(str(data.get('selling_price') or '0'))
        category = ItemCategory.objects.filter(id=data.get('category_id')).first() if data.get('category_id') else None

        item = InventoryItem.objects.create(
            sku=sku,
            name=name,
            brand=data.get('brand', '').strip(),
            model_number=data.get('model_number', '').strip(),
            description=data.get('description', '').strip(),
            unit_of_measure=data.get('unit_of_measure', 'unit').strip() or 'unit',
            category=category,
            current_stock=initial_stock,
            reorder_level=reorder_level,
            max_stock_level=max_stock_level,
            cost_price=cost_price,
            selling_price=selling_price,
        )

        if initial_stock > 0:
            StockMovement.objects.create(
                reference_code=generate_code('INIT', StockMovement, 'reference_code'),
                item=item,
                movement_type=StockMovement.MovementType.ADJUSTMENT,
                reason=StockMovement.IssuanceReason.OPENING,
                qty_in=initial_stock,
                balance_after=initial_stock,
                unit_cost=cost_price,
                notes='Opening stock balance on item creation.',
                performed_by=request.user,
            )

        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='create_item',
            description=f'Created inventory item {item.sku} - {item.name} (Opening stock: {initial_stock}).',
            user=request.user,
            record_id=item.id,
            record_ref=item.sku,
        )
        return JsonResponse({'success': True, 'message': f'Added {item.sku} — {item.name}.', 'id': item.id})
    except (ValueError, InvalidOperation) as exc:
        return JsonResponse({'success': False, 'message': f'Invalid numeric input: {exc}'}, status=400)


@require_POST
@role_required(User.Role.INVENTORY)
def item_update_api(request, item_id):
    item = get_object_or_404(InventoryItem, id=item_id)
    try:
        data = json.loads(request.body)
        item.name = data.get('name', item.name).strip() or item.name
        item.brand = data.get('brand', item.brand).strip()
        item.model_number = data.get('model_number', item.model_number).strip()
        item.description = data.get('description', item.description).strip()
        item.unit_of_measure = data.get('unit_of_measure', item.unit_of_measure).strip() or 'unit'
        item.reorder_level = max(0, int(data.get('reorder_level', item.reorder_level)))
        item.max_stock_level = max(item.reorder_level + 1, int(data.get('max_stock_level', item.max_stock_level)))
        if 'category_id' in data:
            item.category = ItemCategory.objects.filter(id=data['category_id']).first() if data['category_id'] else None
        item.save()

        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='update_item',
            description=f'Updated metadata/thresholds for {item.sku} - {item.name}.',
            user=request.user,
            record_id=item.id,
            record_ref=item.sku,
        )
        return JsonResponse({'success': True, 'message': f'Updated {item.sku}.'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.INVENTORY)
def item_toggle_archive_api(request, item_id):
    item = get_object_or_404(InventoryItem, id=item_id)
    prev = 'active' if item.is_active else 'archived'
    item.is_active = not item.is_active
    item.save(update_fields=['is_active', 'updated_at'])
    curr = 'active' if item.is_active else 'archived'

    log_action(
        module=SystemActionLog.Module.INVENTORY,
        action='archive_item' if not item.is_active else 'restore_item',
        description=f'Changed {item.sku} ({item.name}) from {prev} to {curr}.',
        user=request.user,
        record_id=item.id,
        record_ref=item.sku,
        previous_status=prev,
        new_status=curr,
    )
    return JsonResponse({'success': True, 'message': f'{item.sku} is now {curr}.'})


@role_required(User.Role.INVENTORY)
def archived_list_view(request):
    items = InventoryItem.objects.filter(is_active=False).select_related('category')
    return render(request, 'inventory/archived.html', {'items': items})


@role_required(User.Role.INVENTORY)
def pricing_view(request):
    items = InventoryItem.objects.filter(is_active=True).select_related('category')
    return render(request, 'inventory/pricing.html', {'items': items})


@require_POST
@role_required(User.Role.INVENTORY)
def pricing_update_api(request, item_id):
    item = get_object_or_404(InventoryItem, id=item_id, is_active=True)
    try:
        data = json.loads(request.body)
        cost = Decimal(str(data.get('cost_price', item.cost_price)))
        selling = Decimal(str(data.get('selling_price', item.selling_price)))
        if cost < 0 or selling < 0:
            return JsonResponse({'success': False, 'message': 'Prices cannot be negative.'}, status=400)

        item.cost_price = cost
        item.selling_price = selling
        item.save(update_fields=['cost_price', 'selling_price', 'updated_at'])

        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='update_price',
            description=f'Updated pricing for {item.sku}: Cost ₱{cost:,.2f}, Selling ₱{selling:,.2f}.',
            user=request.user,
            record_id=item.id,
            record_ref=item.sku,
        )
        return JsonResponse({
            'success': True,
            'message': f'Updated pricing for {item.sku}.',
            'margin_pct': float(round(item.profit_margin_pct, 2)),
            'profit_per_unit': float(item.profit_per_unit),
        })
    except (InvalidOperation, ValueError):
        return JsonResponse({'success': False, 'message': 'Invalid price value.'}, status=400)


@role_required(User.Role.INVENTORY)
def stock_out_view(request):
    items = InventoryItem.objects.filter(is_active=True, current_stock__gt=0).select_related('category')
    recent_outs = StockMovement.objects.filter(
        movement_type=StockMovement.MovementType.STOCK_OUT
    ).select_related('item', 'performed_by')[:25]
    reasons = [
        (StockMovement.IssuanceReason.SALES, 'Sales Fulfillment'),
        (StockMovement.IssuanceReason.SHOWROOM, 'Showroom Display'),
        (StockMovement.IssuanceReason.BRANCH_TRANSFER, 'Branch Transfer'),
        (StockMovement.IssuanceReason.INTERNAL_USE, 'Internal Office Use'),
        (StockMovement.IssuanceReason.DAMAGED, 'Damaged / Write-Off'),
    ]
    return render(
        request,
        'inventory/stock_out.html',
        {'items': items, 'recent_outs': recent_outs, 'reasons': reasons},
    )


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def stock_out_process_api(request):
    try:
        data = json.loads(request.body)
        item_id = data.get('item_id')
        qty = int(data.get('quantity') or 0)
        reason = data.get('reason', StockMovement.IssuanceReason.SALES)
        recipient = data.get('recipient_label', '').strip()
        notes = data.get('notes', '').strip()

        if qty <= 0:
            return JsonResponse({'success': False, 'message': 'Quantity must be greater than zero.'}, status=400)

        item = get_object_or_404(InventoryItem.objects.select_for_update(), id=item_id, is_active=True)
        if qty > item.current_stock:
            return JsonResponse(
                {'success': False, 'message': f'Insufficient stock. Only {item.current_stock} unit(s) available.'},
                status=400,
            )

        item.current_stock -= qty
        item.save(update_fields=['current_stock', 'updated_at'])

        ref_code = generate_code('OUT', StockMovement, 'reference_code')
        movement = StockMovement.objects.create(
            reference_code=ref_code,
            item=item,
            movement_type=StockMovement.MovementType.STOCK_OUT,
            reason=reason,
            qty_out=qty,
            balance_after=item.current_stock,
            unit_cost=item.cost_price,
            recipient_label=recipient,
            notes=notes,
            performed_by=request.user,
        )

        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='stock_out',
            description=f'Stock-Out {ref_code}: {qty} x {item.name} ({item.sku}) — {movement.get_reason_display()}. Balance: {item.current_stock}.',
            user=request.user,
            record_id=movement.id,
            record_ref=ref_code,
        )

        if item.current_stock <= item.reorder_level:
            notify_role(
                role=User.Role.INVENTORY,
                module=SystemActionLog.Module.INVENTORY,
                message=f'Low stock alert: {item.name} ({item.sku}) dropped to {item.current_stock} unit(s) (reorder level: {item.reorder_level}).',
                level=Notification.Level.WARNING,
                record_ref=item.sku,
                link_url='/inventory/',
            )

        return JsonResponse({
            'success': True,
            'message': f'Recorded Stock-Out {ref_code} ({qty} unit(s)). Remaining stock: {item.current_stock}.',
            'reference_code': ref_code,
            'balance_after': item.current_stock,
        })
    except ValueError:
        return JsonResponse({'success': False, 'message': 'Invalid quantity.'}, status=400)


@role_required(User.Role.INVENTORY, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def reports_view(request):
    items = InventoryItem.objects.filter(is_active=True).select_related('category')
    movements = StockMovement.objects.select_related('item', 'performed_by')[:50]

    total_cost_val = sum((i.total_cost_value for i in items), Decimal('0.00'))
    total_sales_val = sum((i.total_sales_value for i in items), Decimal('0.00'))
    potential_profit = total_sales_val - total_cost_val
    low_items = [i for i in items if i.stock_status in ('low_stock', 'out_of_stock')]

    return render(
        request,
        'inventory/reports.html',
        {
            'items': items,
            'movements': movements,
            'low_items': low_items,
            'total_cost_val': total_cost_val,
            'total_sales_val': total_sales_val,
            'potential_profit': potential_profit,
            'total_units': sum(i.current_stock for i in items),
        },
    )


@require_POST
@role_required(User.Role.PURCHASING, User.Role.INVENTORY, User.Role.SUPER_ADMIN)
def category_create_api(request):
    data = json.loads(request.body)
    name = data.get('name', '').strip()
    if not name:
        return JsonResponse({'success': False, 'message': 'Category name is required.'}, status=400)
    if ItemCategory.objects.filter(name__iexact=name).exists():
        return JsonResponse({'success': False, 'message': 'Category already exists.'}, status=400)
    cat = ItemCategory.objects.create(name=name, description=data.get('description', '').strip())
    log_action(
        module=SystemActionLog.Module.INVENTORY,
        action='create_category',
        description=f'Created item category "{cat.name}".',
        user=request.user,
        record_id=cat.id,
        record_ref=cat.name,
    )
    return JsonResponse({'success': True, 'id': cat.id, 'name': cat.name, 'message': f'Category "{cat.name}" added.'})


# ===================== CSV EXPORTS (EXCEL-READY UTF-8 BOM) =====================

@role_required(User.Role.INVENTORY, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def export_valuation_csv(request):
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = f'attachment; filename="cebapp_inventory_valuation_{timezone.localdate()}.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'SKU', 'Item Name', 'Brand', 'Model', 'Category', 'On Hand', 'Reorder Level',
        'Status', 'Unit Cost (PHP)', 'Selling Price (PHP)', 'Total Cost Value (PHP)', 'Total Retail Value (PHP)', 'Margin %',
    ])
    for i in InventoryItem.objects.filter(is_active=True).select_related('category'):
        writer.writerow([
            i.sku, i.name, i.brand, i.model_number, i.category.name if i.category else 'Uncategorized',
            i.current_stock, i.reorder_level, i.stock_status_label,
            f'{i.cost_price:.2f}', f'{i.selling_price:.2f}',
            f'{i.total_cost_value:.2f}', f'{i.total_sales_value:.2f}', f'{i.profit_margin_pct:.2f}%',
        ])
    return response


@role_required(User.Role.INVENTORY, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def export_movements_csv(request):
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = f'attachment; filename="cebapp_stock_movements_{timezone.localdate()}.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'Timestamp', 'Reference', 'SKU', 'Item Name', 'Movement Type', 'Reason',
        'Qty In', 'Qty Out', 'Balance After', 'Unit Cost (PHP)', 'Recipient/Source', 'Performed By', 'Notes',
    ])
    for m in StockMovement.objects.select_related('item', 'performed_by').all():
        writer.writerow([
            timezone.localtime(m.created_at).strftime('%Y-%m-%d %H:%M:%S'),
            m.reference_code, m.item.sku, m.item.name, m.get_movement_type_display(), m.get_reason_display(),
            m.qty_in, m.qty_out, m.balance_after, f'{m.unit_cost:.2f}',
            m.recipient_label, m.performed_by.full_name if m.performed_by else 'System', m.notes,
        ])
    return response


# ===================== PHYSICAL CYCLE COUNT & STOCK ADJUSTMENTS =====================

@role_required(User.Role.INVENTORY, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def adjustment_list_view(request):
    adjustments = StockAdjustment.objects.select_related('item', 'submitted_by', 'reviewed_by').all()
    items = InventoryItem.objects.filter(is_active=True).order_by('name')
    items_json = json.dumps([
        {'id': i.id, 'sku': i.sku, 'name': i.name, 'brand': i.brand, 'current_stock': i.current_stock}
        for i in items
    ])
    return render(
        request,
        'inventory/adjustments.html',
        {
            'adjustments': adjustments,
            'items_json': items_json,
            'reasons': StockAdjustment.Reason.choices,
            'pending_count': adjustments.filter(status=StockAdjustment.Status.PENDING).count(),
            'approved_count': adjustments.filter(status=StockAdjustment.Status.APPROVED).count(),
            'rejected_count': adjustments.filter(status=StockAdjustment.Status.REJECTED).count(),
        },
    )


@require_POST
@role_required(User.Role.INVENTORY)
def adjustment_create_api(request):
    try:
        data = json.loads(request.body)
        item = get_object_or_404(InventoryItem, id=data.get('item_id'), is_active=True)
        counted_qty = max(0, int(data.get('counted_qty', 0)))
        variance = counted_qty - item.current_stock
        if variance == 0:
            return JsonResponse({'success': False, 'message': 'Counted quantity equals system quantity (0 variance).'}, status=400)

        code = generate_code('ADJ', StockAdjustment, 'code')
        adj = StockAdjustment.objects.create(
            code=code,
            item=item,
            system_qty=item.current_stock,
            counted_qty=counted_qty,
            variance=variance,
            reason=data.get('reason', StockAdjustment.Reason.CYCLE_COUNT),
            notes=(data.get('notes') or '').strip(),
            status=StockAdjustment.Status.PENDING,
            submitted_by=request.user,
        )
        sign = '+' if variance > 0 else ''
        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='submit_stock_adjustment',
            description=f'Submitted cycle count variance {adj.code} for {item.sku} ({item.current_stock} -> {counted_qty}, {sign}{variance}) pending Management approval.',
            user=request.user,
            record_id=adj.id,
            record_ref=adj.code,
            new_status=adj.status,
        )
        notify_role(
            role=User.Role.TOP_MANAGEMENT,
            module=SystemActionLog.Module.INVENTORY,
            message=f'Stock Adjustment Approval Needed: {adj.code} for {item.name} ({sign}{variance} units) — {adj.get_reason_display()}.',
            level=Notification.Level.WARNING,
            record_ref=adj.code,
            link_url='/inventory/adjustments/',
        )
        return JsonResponse({'success': True, 'id': adj.id, 'code': adj.code, 'message': f'Submitted {adj.code} to Top Management for approval.'})
    except ValueError:
        return JsonResponse({'success': False, 'message': 'Invalid counted quantity.'}, status=400)


@require_POST
@role_required(User.Role.TOP_MANAGEMENT)
@transaction.atomic
def adjustment_review_api(request, adj_id):
    adj = get_object_or_404(StockAdjustment.objects.select_for_update(), id=adj_id)
    if adj.status != StockAdjustment.Status.PENDING:
        return JsonResponse({'success': False, 'message': 'This adjustment has already been reviewed.'}, status=400)

    data = json.loads(request.body)
    decision = data.get('decision')
    review_notes = (data.get('review_notes') or '').strip()

    if decision not in ('approve', 'reject'):
        return JsonResponse({'success': False, 'message': 'Invalid decision.'}, status=400)

    prev = adj.status
    adj.reviewed_by = request.user
    adj.reviewed_at = timezone.now()
    adj.review_notes = review_notes

    if decision == 'approve':
        item = InventoryItem.objects.select_for_update().get(id=adj.item_id)
        new_stock = max(0, item.current_stock + adj.variance)
        delta = new_stock - item.current_stock
        item.current_stock = new_stock
        item.save(update_fields=['current_stock', 'updated_at'])

        StockMovement.objects.create(
            reference_code=adj.code,
            item=item,
            movement_type=StockMovement.MovementType.ADJUSTMENT,
            reason=StockMovement.IssuanceReason.DAMAGED if adj.reason == StockAdjustment.Reason.DAMAGED else StockMovement.IssuanceReason.OPENING,
            qty_in=delta if delta > 0 else 0,
            qty_out=abs(delta) if delta < 0 else 0,
            balance_after=item.current_stock,
            unit_cost=item.cost_price,
            recipient_label='Cycle Count Adjustment',
            notes=f'{adj.get_reason_display()}: {adj.notes} | Approved by {request.user.full_name}. {review_notes}'.strip(),
            performed_by=request.user,
        )
        adj.status = StockAdjustment.Status.APPROVED
        msg = f'Approved {adj.code}. {item.sku} stock updated to {item.current_stock}.'
    else:
        adj.status = StockAdjustment.Status.REJECTED
        msg = f'Rejected stock adjustment {adj.code}.'

    adj.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_notes'])
    log_action(
        module=SystemActionLog.Module.INVENTORY,
        action=f'{decision}_stock_adjustment',
        description=msg,
        user=request.user,
        record_id=adj.id,
        record_ref=adj.code,
        previous_status=prev,
        new_status=adj.status,
    )
    notify_role(
        role=User.Role.INVENTORY,
        module=SystemActionLog.Module.INVENTORY,
        message=msg,
        level=Notification.Level.SUCCESS if decision == 'approve' else Notification.Level.WARNING,
        record_ref=adj.code,
        link_url='/inventory/adjustments/',
    )
    return JsonResponse({'success': True, 'status': adj.status, 'message': msg})


# ===================== APPLIANCE SERIAL NUMBER & WARRANTY TRACKING =====================

@role_required(User.Role.INVENTORY, User.Role.PURCHASING, User.Role.TOP_MANAGEMENT, User.Role.SUPER_ADMIN)
def unit_list_view(request):
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    prefill_grn_id = request.GET.get('grn', '').strip()

    units = ApplianceUnit.objects.select_related('item', 'supplier', 'grn').all()
    if q:
        units = units.filter(
            Q(serial_number__icontains=q)
            | Q(item__name__icontains=q)
            | Q(item__brand__icontains=q)
            | Q(customer_or_recipient__icontains=q)
        )
    if status_filter:
        units = units.filter(status=status_filter)

    all_units = ApplianceUnit.objects.all()
    today = timezone.localdate()
    stats = {
        'total': all_units.count(),
        'in_stock': all_units.filter(status=ApplianceUnit.Status.IN_STOCK).count(),
        'under_warranty': all_units.filter(warranty_expiry_date__gte=today).count(),
        'claims': all_units.filter(status=ApplianceUnit.Status.WARRANTY_CLAIM).count(),
    }

    return render(
        request,
        'inventory/units.html',
        {
            'units': units,
            'items': InventoryItem.objects.filter(is_active=True),
            'suppliers': Supplier.objects.filter(is_active=True),
            'grns': GoodsReceivedNote.objects.select_related('delivery__purchase_order')[:30],
            'status_choices': ApplianceUnit.Status.choices,
            'stats': stats,
            'q': q,
            'status_filter': status_filter,
            'prefill_grn_id': prefill_grn_id,
            'today_iso': today.isoformat(),
        },
    )


@require_POST
@role_required(User.Role.INVENTORY)
@transaction.atomic
def unit_register_api(request):
    try:
        data = json.loads(request.body)
        item = get_object_or_404(InventoryItem, id=data.get('item_id'), is_active=True)
        raw_serials = data.get('serial_numbers', '')
        serials = [s.strip() for chunk in raw_serials.splitlines() for s in chunk.split(',') if s.strip()]
        if not serials:
            return JsonResponse({'success': False, 'message': 'Enter at least one serial number.'}, status=400)

        existing = set(ApplianceUnit.objects.filter(serial_number__in=serials).values_list('serial_number', flat=True))
        if existing:
            return JsonResponse({'success': False, 'message': f'Duplicate serial number(s): {", ".join(sorted(existing))}'}, status=400)

        supplier = Supplier.objects.filter(id=data.get('supplier_id')).first() if data.get('supplier_id') else None
        grn = GoodsReceivedNote.objects.select_related('delivery__purchase_order__supplier').filter(id=data.get('grn_id')).first() if data.get('grn_id') else None
        if grn and not supplier:
            supplier = grn.delivery.purchase_order.supplier

        received_date_str = data.get('received_date') or timezone.localdate().isoformat()
        received_date = timezone.datetime.strptime(received_date_str, '%Y-%m-%d').date()
        warranty_months = max(0, int(data.get('warranty_months') or 12))
        expiry_date = received_date + timedelta(days=30 * warranty_months) if warranty_months > 0 else None

        created = []
        for sn in serials:
            created.append(ApplianceUnit(
                serial_number=sn,
                item=item,
                supplier=supplier,
                grn=grn,
                received_date=received_date,
                warranty_months=warranty_months,
                warranty_expiry_date=expiry_date,
                notes=(data.get('notes') or '').strip(),
                registered_by=request.user,
            ))
        ApplianceUnit.objects.bulk_create(created)

        log_action(
            module=SystemActionLog.Module.INVENTORY,
            action='register_serial_units',
            description=f'Registered {len(created)} serial unit(s) for {item.sku} ({item.name}), warranty {warranty_months} mos.',
            user=request.user,
            record_id=item.id,
            record_ref=item.sku,
        )
        return JsonResponse({'success': True, 'count': len(created), 'message': f'Registered {len(created)} appliance unit(s).'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@require_POST
@role_required(User.Role.INVENTORY)
def unit_update_api(request, unit_id):
    unit = get_object_or_404(ApplianceUnit, id=unit_id)
    data = json.loads(request.body)
    new_status = data.get('status', unit.status)
    if new_status not in dict(ApplianceUnit.Status.choices):
        return JsonResponse({'success': False, 'message': 'Invalid unit status.'}, status=400)

    prev = unit.status
    unit.status = new_status
    unit.customer_or_recipient = (data.get('customer_or_recipient') or '').strip()
    unit.save(update_fields=['status', 'customer_or_recipient', 'updated_at'])

    log_action(
        module=SystemActionLog.Module.INVENTORY,
        action='update_serial_unit',
        description=f'Updated unit {unit.serial_number} ({unit.item.name}) to {unit.get_status_display()} ({unit.customer_or_recipient or "—"}).',
        user=request.user,
        record_id=unit.id,
        record_ref=unit.serial_number,
        previous_status=prev,
        new_status=new_status,
    )
    return JsonResponse({'success': True, 'message': f'Updated unit {unit.serial_number}.'})
