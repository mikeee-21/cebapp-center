from django.conf import settings
from django.db import models

from apps.purchasing.models import PurchaseOrder, PurchaseOrderItem, Supplier


class Delivery(models.Model):
    class Status(models.TextChoices):
        ACCEPTED = 'accepted', 'Fully Accepted'
        PARTIAL = 'partial', 'Partially Accepted / Discrepancy'
        REJECTED = 'rejected', 'Fully Rejected'

    code = models.CharField(max_length=40, unique=True)
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='deliveries')
    supplier_dr_number = models.CharField(max_length=100)
    dr_document = models.FileField(upload_to='delivery_receipts/', null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACCEPTED)
    has_discrepancy = models.BooleanField(default=False)
    remarks = models.TextField(blank=True)

    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='deliveries_received',
    )
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = 'Deliveries'
        ordering = ['-received_at']

    def __str__(self):
        return f"{self.code} ({self.purchase_order.code})"


class DeliveryItem(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name='items')
    po_item = models.ForeignKey(PurchaseOrderItem, on_delete=models.CASCADE, related_name='delivery_items')
    qty_delivered = models.PositiveIntegerField(default=0)
    qty_accepted = models.PositiveIntegerField(default=0)
    qty_rejected = models.PositiveIntegerField(default=0)
    rejection_reason = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.delivery.code} | {self.po_item.item_name} (Acc: {self.qty_accepted}, Rej: {self.qty_rejected})"


class GoodsReceivedNote(models.Model):
    """Official Receiving Memo / GRN generated directly upon delivery inspection."""

    class Type(models.TextChoices):
        COMPLETE = 'complete', 'Complete Delivery'
        PARTIAL = 'partial', 'Partial Delivery'
        REJECTED = 'rejected', 'Rejected Delivery'

    code = models.CharField(max_length=40, unique=True)
    delivery = models.OneToOneField(Delivery, on_delete=models.CASCADE, related_name='grn')
    grn_type = models.CharField(max_length=20, choices=Type.choices, default=Type.COMPLETE)
    stocked_in = models.BooleanField(default=True)
    remarks = models.TextField(blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='grns_issued',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def total_accepted(self):
        return sum(i.qty_accepted for i in self.delivery.items.all())

    @property
    def total_rejected(self):
        return sum(i.qty_rejected for i in self.delivery.items.all())

    def __str__(self):
        return f"{self.code} ({self.delivery.purchase_order.code})"


class ReturnCase(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Open (Awaiting Purchasing)'
        WITH_SUPPLIER = 'with_supplier', 'Coordinating with Supplier'
        RESOLVED = 'resolved', 'Resolved (Replaced / Credited)'
        CLOSED = 'closed', 'Closed'

    code = models.CharField(max_length=40, unique=True)
    delivery = models.ForeignKey(Delivery, on_delete=models.SET_NULL, null=True, blank=True, related_name='return_cases')
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name='return_cases')
    supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL, null=True, blank=True, related_name='return_cases')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    reason = models.TextField()
    resolution_notes = models.TextField(blank=True)

    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='return_cases_initiated',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def total_returned_qty(self):
        return sum(i.quantity for i in self.items.all())

    def __str__(self):
        return f"{self.code} ({self.get_status_display()})"


class ReturnItem(models.Model):
    return_case = models.ForeignKey(ReturnCase, on_delete=models.CASCADE, related_name='items')
    po_item = models.ForeignKey(PurchaseOrderItem, on_delete=models.SET_NULL, null=True, blank=True)
    item_name = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField(default=1)
    detail = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.return_case.code}: {self.quantity} x {self.item_name}"
