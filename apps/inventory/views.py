import json
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import generate_code, log_action, notify_role

from .models import InventoryItem, ItemCategory, StockMovement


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
