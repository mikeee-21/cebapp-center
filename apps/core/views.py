from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import F, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User, UserSession
from apps.inventory.models import InventoryItem, StockMovement
from apps.purchasing.models import CanvassBatch, PurchaseOrder, Supplier
from apps.receiving.models import Delivery, GoodsReceivedNote, ReturnCase
from apps.requisitions.models import PurchaseRequisition

from .models import Notification, SystemActionLog


def permission_denied_view(request, exception=None):
    return render(request, 'errors/403.html', status=403)


@login_required
def dashboard_view(request):
    active_items = InventoryItem.objects.filter(is_active=True)
    low_stock_items = active_items.filter(current_stock__lte=F('reorder_level')).select_related('category')[:8]
    total_cost_value = sum((i.total_cost_value for i in active_items), Decimal('0.00'))

    context = {
        'stats': {
            'active_skus': active_items.count(),
            'total_units': active_items.aggregate(s=Sum('current_stock'))['s'] or 0,
            'low_stock_count': active_items.filter(current_stock__lte=F('reorder_level')).count(),
            'inventory_value': total_cost_value,
            'open_prs': PurchaseRequisition.objects.filter(
                status__in=[PurchaseRequisition.Status.SUBMITTED, PurchaseRequisition.Status.RETURNED]
            ).count(),
            'open_canvasses': CanvassBatch.objects.filter(status=CanvassBatch.Status.OPEN).count(),
            'pending_approvals': CanvassBatch.objects.filter(status=CanvassBatch.Status.PENDING_APPROVAL).count(),
            'active_pos': PurchaseOrder.objects.exclude(
                status__in=[PurchaseOrder.Status.COMPLETED, PurchaseOrder.Status.CANCELLED]
            ).count(),
            'discrepancy_deliveries': Delivery.objects.filter(has_discrepancy=True).count(),
            'open_returns': ReturnCase.objects.filter(
                status__in=[ReturnCase.Status.OPEN, ReturnCase.Status.WITH_SUPPLIER]
            ).count(),
            'active_suppliers': Supplier.objects.filter(is_active=True).count(),
            'active_users': User.objects.filter(is_active=True).count(),
        },
        'low_stock_items': low_stock_items,
        'pending_batches': CanvassBatch.objects.filter(
            status=CanvassBatch.Status.PENDING_APPROVAL
        ).select_related('requisition', 'created_by')[:5],
        'recent_pos': PurchaseOrder.objects.select_related('supplier', 'requisition')[:6],
        'recent_grns': GoodsReceivedNote.objects.select_related(
            'delivery', 'delivery__purchase_order', 'delivery__purchase_order__supplier'
        )[:5],
        'recent_logs': SystemActionLog.objects.select_related('user')[:10],
        'recent_movements': StockMovement.objects.select_related('item', 'performed_by')[:6],
    }
    return render(request, 'core/dashboard.html', context)


@login_required
def notifications_view(request):
    notifs = Notification.objects.filter(recipient=request.user)[:60]
    return render(request, 'core/notifications.html', {'notifications': notifs})


@require_POST
@login_required
def notifications_mark_all_read_api(request):
    Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'success': True, 'message': 'All notifications marked as read.'})


@role_required(User.Role.SUPER_ADMIN)
def audit_logs_view(request):
    module_filter = request.GET.get('module', '').strip()
    logs = SystemActionLog.objects.select_related('user').all()
    if module_filter:
        logs = logs.filter(module=module_filter)
    sessions = UserSession.objects.select_related('user')[:30]
    return render(
        request,
        'core/audit_logs.html',
        {
            'logs': logs[:100],
            'sessions': sessions,
            'modules': SystemActionLog.Module.choices,
            'module_filter': module_filter,
        },
    )
