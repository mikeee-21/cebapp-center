import csv
import json
from collections import defaultdict
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import F, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required
from apps.accounts.models import User, UserSession
from apps.inventory.models import InventoryItem, StockAdjustment, StockMovement
from apps.purchasing.models import CanvassBatch, PurchaseOrder, Supplier, SupplierInvoice
from apps.receiving.models import Delivery, GoodsReceivedNote, ReturnCase
from apps.requisitions.models import PurchaseRequisition

from .models import Notification, SystemActionLog


def permission_denied_view(request, exception=None):
    return render(request, 'errors/403.html', status=403)


@login_required
def dashboard_view(request):
    active_items = list(InventoryItem.objects.filter(is_active=True).select_related('category'))
    low_stock_items = [i for i in active_items if i.current_stock <= i.reorder_level][:8]
    total_cost_value = sum((i.total_cost_value for i in active_items), Decimal('0.00'))

    # Chart 1: Top Suppliers by Approved PO Spend
    supplier_spend = defaultdict(Decimal)
    all_pos = list(PurchaseOrder.objects.exclude(status=PurchaseOrder.Status.CANCELLED).select_related('supplier').prefetch_related('items'))
    for po in all_pos:
        supplier_spend[po.supplier.name] += po.total_amount
    top_suppliers = sorted(supplier_spend.items(), key=lambda x: x[1], reverse=True)[:6]

    # Chart 2: Inventory Valuation by Top Categories
    cat_val = defaultdict(Decimal)
    for item in active_items:
        cat_name = item.category.name if item.category else 'Uncategorized'
        cat_val[cat_name] += item.total_cost_value
    top_cats = sorted(cat_val.items(), key=lambda x: x[1], reverse=True)[:6]

    # Chart 3: Stock-In vs Stock-Out Trend by Month (last 6 buckets with activity)
    month_in = defaultdict(int)
    month_out = defaultdict(int)
    for mv in StockMovement.objects.all().order_by('created_at'):
        label = timezone.localtime(mv.created_at).strftime('%b %Y')
        month_in[label] += mv.qty_in
        month_out[label] += mv.qty_out
    month_labels = list(dict.fromkeys(list(month_in.keys()) + list(month_out.keys())))[-6:]

    charts_data = {
        'supplier_labels': [s[0][:24] for s in top_suppliers],
        'supplier_values': [float(s[1]) for s in top_suppliers],
        'category_labels': [c[0] for c in top_cats],
        'category_values': [float(c[1]) for c in top_cats],
        'movement_labels': month_labels,
        'movement_in': [month_in[m] for m in month_labels],
        'movement_out': [month_out[m] for m in month_labels],
    }

    unpaid_invoices = SupplierInvoice.objects.exclude(payment_status=SupplierInvoice.PaymentStatus.PAID)
    outstanding_payables = sum((inv.balance_due for inv in unpaid_invoices), Decimal('0.00'))

    context = {
        'stats': {
            'active_skus': len(active_items),
            'total_units': sum(i.current_stock for i in active_items),
            'low_stock_count': sum(1 for i in active_items if i.current_stock <= i.reorder_level),
            'inventory_value': total_cost_value,
            'open_prs': PurchaseRequisition.objects.filter(
                status__in=[PurchaseRequisition.Status.SUBMITTED, PurchaseRequisition.Status.RETURNED]
            ).count(),
            'open_canvasses': CanvassBatch.objects.filter(status=CanvassBatch.Status.OPEN).count(),
            'pending_approvals': CanvassBatch.objects.filter(status=CanvassBatch.Status.PENDING_APPROVAL).count(),
            'pending_adjustments': StockAdjustment.objects.filter(status=StockAdjustment.Status.PENDING).count(),
            'active_pos': PurchaseOrder.objects.exclude(
                status__in=[PurchaseOrder.Status.COMPLETED, PurchaseOrder.Status.CANCELLED]
            ).count(),
            'discrepancy_deliveries': Delivery.objects.filter(has_discrepancy=True).count(),
            'open_returns': ReturnCase.objects.filter(
                status__in=[ReturnCase.Status.OPEN, ReturnCase.Status.WITH_SUPPLIER]
            ).count(),
            'active_suppliers': Supplier.objects.filter(is_active=True).count(),
            'active_users': User.objects.filter(is_active=True).count(),
            'outstanding_payables': outstanding_payables,
        },
        'charts_json': json.dumps(charts_data),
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


@role_required(User.Role.SUPER_ADMIN)
def export_audit_logs_csv(request):
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = f'attachment; filename="cebapp_audit_logs_{timezone.localdate()}.csv"'
    writer = csv.writer(response)
    writer.writerow(['Timestamp', 'Module', 'Action', 'User', 'Record Ref', 'Prev Status', 'New Status', 'Description'])
    for log in SystemActionLog.objects.select_related('user').all():
        writer.writerow([
            timezone.localtime(log.created_at).strftime('%Y-%m-%d %H:%M:%S'),
            log.module, log.action, log.user.full_name if log.user else 'System',
            log.record_ref, log.previous_status, log.new_status, log.description,
        ])
    return response
