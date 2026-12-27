from django.db.models import F

from apps.core.models import Notification


def erp_globals(request):
    if not request.user.is_authenticated:
        return {}

    from apps.inventory.models import InventoryItem, StockAdjustment
    from apps.purchasing.models import CanvassBatch, PurchaseOrder, SupplierInvoice
    from apps.receiving.models import ReturnCase
    from apps.requisitions.models import ItemRequest, PurchaseRequisition

    unread_qs = Notification.objects.filter(recipient=request.user, is_read=False)
    recent_notifs = Notification.objects.filter(recipient=request.user)[:8]

    nav_counts = {
        'low_stock': InventoryItem.objects.filter(
            is_active=True, current_stock__lte=F('reorder_level')
        ).count(),
        'pending_adjustments': StockAdjustment.objects.filter(
            status=StockAdjustment.Status.PENDING
        ).count(),
        'pending_item_requests': ItemRequest.objects.filter(
            status__in=[ItemRequest.Status.PENDING, ItemRequest.Status.PARTIALLY_ISSUED]
        ).count(),
        'open_prs': PurchaseRequisition.objects.filter(
            status__in=[
                PurchaseRequisition.Status.SUBMITTED,
                PurchaseRequisition.Status.RETURNED,
            ]
        ).count(),
        'pending_approvals': CanvassBatch.objects.filter(
            status=CanvassBatch.Status.PENDING_APPROVAL
        ).count(),
        'unpaid_invoices': SupplierInvoice.objects.exclude(
            payment_status=SupplierInvoice.PaymentStatus.PAID
        ).count(),
        'in_transit_pos': PurchaseOrder.objects.filter(
            status__in=[
                PurchaseOrder.Status.ORDERED,
                PurchaseOrder.Status.IN_TRANSIT,
                PurchaseOrder.Status.PARTIALLY_RECEIVED,
            ]
        ).count(),
        'open_returns': ReturnCase.objects.filter(
            status__in=[ReturnCase.Status.OPEN, ReturnCase.Status.WITH_SUPPLIER]
        ).count(),
    }

    return {
        'unread_notifications_count': unread_qs.count(),
        'recent_notifications': recent_notifs,
        'nav_counts': nav_counts,
    }
