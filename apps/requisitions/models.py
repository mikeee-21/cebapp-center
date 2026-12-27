from django.conf import settings
from django.db import models

from apps.accounts.models import Department
from apps.inventory.models import InventoryItem, ItemCategory


class PurchaseRequisition(models.Model):
    class Priority(models.TextChoices):
        NORMAL = 'normal', 'Normal'
        URGENT = 'urgent', 'Urgent'

    class Status(models.TextChoices):
        SUBMITTED = 'submitted', 'Submitted to Purchasing'
        RETURNED = 'returned', 'Returned for Revision'
        CANVASSING = 'canvassing', 'In Supplier Canvassing'
        PENDING_APPROVAL = 'pending_approval', 'Pending Management Approval'
        APPROVED = 'approved', 'Approved (POs Issued)'
        REJECTED = 'rejected', 'Rejected by Management'
        COMPLETED = 'completed', 'Completed'
        CANCELLED = 'cancelled', 'Cancelled'

    code = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=200)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    needed_by_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.SUBMITTED)
    remarks = models.TextField(blank=True)
    return_reason = models.TextField(blank=True)

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='purchase_requisitions',
    )
    requesting_department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='purchase_requisitions',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def total_quantity(self):
        return sum(i.quantity for i in self.items.all())

    def __str__(self):
        return f"{self.code} — {self.title}"


class PurchaseRequisitionItem(models.Model):
    requisition = models.ForeignKey(
        PurchaseRequisition,
        on_delete=models.CASCADE,
        related_name='items',
    )
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='requisition_items',
    )
    category = models.ForeignKey(
        ItemCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    item_name = models.CharField(max_length=255)
    brand = models.CharField(max_length=120, blank=True)
    model_number = models.CharField(max_length=120, blank=True)
    unit_of_measure = models.CharField(max_length=40, default='unit')
    quantity = models.PositiveIntegerField(default=1)
    specifications = models.TextField(blank=True)

    def __str__(self):
        return f"{self.requisition.code}: {self.quantity} x {self.item_name}"


class ItemRequest(models.Model):
    """Internal Item / Supply Request initiated by any department and fulfilled by Inventory."""

    class Priority(models.TextChoices):
        NORMAL = 'normal', 'Normal'
        URGENT = 'urgent', 'Urgent'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending Inventory Review'
        PARTIALLY_ISSUED = 'partially_issued', 'Partially Issued'
        IN_PROCUREMENT = 'in_procurement', 'Converted to PR (Out of Stock)'
        ISSUED = 'issued', 'Issued / Fulfilled'
        DECLINED = 'declined', 'Declined'

    code = models.CharField(max_length=40, unique=True)
    purpose = models.CharField(max_length=200)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING)
    remarks = models.TextField(blank=True)
    decision_notes = models.TextField(blank=True)

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='item_requests',
    )
    requesting_department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='item_requests',
    )
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='item_requests_handled',
    )
    linked_pr = models.ForeignKey(
        PurchaseRequisition,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_item_requests',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def total_requested(self):
        return sum(i.quantity_requested for i in self.items.all())

    @property
    def total_issued(self):
        return sum(i.quantity_issued for i in self.items.all())

    @property
    def has_shortfall(self):
        return any(i.shortfall_qty > 0 for i in self.items.all())

    @property
    def has_issuable_stock(self):
        return any(i.issuable_now_qty > 0 for i in self.items.all())

    def __str__(self):
        return f"{self.code} — {self.purpose}"


class ItemRequestLine(models.Model):
    item_request = models.ForeignKey(
        ItemRequest,
        on_delete=models.CASCADE,
        related_name='items',
    )
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='internal_request_lines',
    )
    category = models.ForeignKey(
        ItemCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    item_name = models.CharField(max_length=255)
    brand = models.CharField(max_length=120, blank=True)
    model_number = models.CharField(max_length=120, blank=True)
    unit_of_measure = models.CharField(max_length=40, default='unit')
    quantity_requested = models.PositiveIntegerField(default=1)
    quantity_issued = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=255, blank=True)

    @property
    def quantity_remaining(self):
        return max(0, self.quantity_requested - self.quantity_issued)

    @property
    def live_stock(self):
        return self.inventory_item.current_stock if self.inventory_item else 0

    @property
    def issuable_now_qty(self):
        return min(self.quantity_remaining, self.live_stock)

    @property
    def shortfall_qty(self):
        return max(0, self.quantity_remaining - self.live_stock)

    @property
    def availability_status(self):
        if self.quantity_remaining == 0:
            return 'fulfilled'
        if self.live_stock >= self.quantity_remaining:
            return 'in_stock'
        if self.live_stock > 0:
            return 'partial_stock'
        return 'out_of_stock'

    def __str__(self):
        return f"{self.item_request.code}: {self.item_name} ({self.quantity_issued}/{self.quantity_requested})"
