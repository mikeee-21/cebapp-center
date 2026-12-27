from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.inventory.models import InventoryItem, ItemCategory
from apps.requisitions.models import PurchaseRequisition, PurchaseRequisitionItem


class Supplier(models.Model):
    name = models.CharField(max_length=255, unique=True)
    contact_person = models.CharField(max_length=200, blank=True)
    contact_number = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    business_type = models.CharField(max_length=120, default='Appliance Distributor')
    specialty = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    categories = models.ManyToManyField(
        ItemCategory,
        through='SupplierCategory',
        related_name='suppliers',
        blank=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='suppliers_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class SupplierCategory(models.Model):
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='category_links')
    category = models.ForeignKey(ItemCategory, on_delete=models.CASCADE, related_name='supplier_links')
    best_rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        unique_together = ('supplier', 'category')

    def __str__(self):
        return f"{self.supplier.name} — {self.category.name}"


class CanvassBatch(models.Model):
    """Replaces legacy Parent_PO: an RFQ / Supplier Canvassing batch for a Purchase Requisition."""

    class Status(models.TextChoices):
        OPEN = 'open', 'Open Canvassing'
        PENDING_APPROVAL = 'pending_approval', 'Pending Management Approval'
        APPROVED = 'approved', 'Approved (POs Generated)'
        REJECTED = 'rejected', 'Rejected / Revise Quotes'

    code = models.CharField(max_length=40, unique=True)
    requisition = models.ForeignKey(
        PurchaseRequisition,
        on_delete=models.CASCADE,
        related_name='canvass_batches',
    )
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.OPEN)
    invited_suppliers = models.ManyToManyField(Supplier, related_name='canvass_batches', blank=True)
    remarks = models.TextField(blank=True)
    decision_notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='canvasses_created',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='canvasses_approved',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.code} ({self.requisition.code})"


class CanvassQuote(models.Model):
    canvass_batch = models.ForeignKey(CanvassBatch, on_delete=models.CASCADE, related_name='quotes')
    requisition_item = models.ForeignKey(PurchaseRequisitionItem, on_delete=models.CASCADE, related_name='quotes')
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='quotes')
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    lead_time_days = models.PositiveIntegerField(default=7)
    notes = models.CharField(max_length=255, blank=True)
    is_selected = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('canvass_batch', 'requisition_item', 'supplier')
        ordering = ['unit_price']

    @property
    def total_price(self):
        return self.unit_price * self.requisition_item.quantity

    def __str__(self):
        return f"{self.canvass_batch.code} | {self.supplier.name}: ₱{self.unit_price}"


class PurchaseOrder(models.Model):
    """Replaces legacy Final_PO: official PO awarded to a winning supplier."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Approved / Ready to Order'
        ORDERED = 'ordered', 'Ordered (Sent to Supplier)'
        IN_TRANSIT = 'in_transit', 'In Transit'
        PARTIALLY_RECEIVED = 'partially_received', 'Partially Received'
        COMPLETED = 'completed', 'Completed'
        CANCELLED = 'cancelled', 'Cancelled'

    code = models.CharField(max_length=40, unique=True)
    canvass_batch = models.ForeignKey(CanvassBatch, on_delete=models.CASCADE, related_name='purchase_orders')
    requisition = models.ForeignKey(PurchaseRequisition, on_delete=models.CASCADE, related_name='purchase_orders')
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='purchase_orders')
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.DRAFT)
    expected_delivery_date = models.DateField(null=True, blank=True)
    ordered_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pos_approved',
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pos_issued',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def total_amount(self):
        return sum((i.line_total for i in self.items.all()), Decimal('0.00'))

    @property
    def total_ordered_qty(self):
        return sum(i.quantity_ordered for i in self.items.all())

    @property
    def total_received_qty(self):
        return sum(i.quantity_received for i in self.items.all())

    @property
    def fulfillment_pct(self):
        ordered = self.total_ordered_qty
        return round((self.total_received_qty / ordered) * 100) if ordered else 0

    def __str__(self):
        return f"{self.code} — {self.supplier.name}"


class PurchaseOrderItem(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='items')
    requisition_item = models.ForeignKey(
        PurchaseRequisitionItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    inventory_item = models.ForeignKey(
        InventoryItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    item_name = models.CharField(max_length=255)
    brand = models.CharField(max_length=120, blank=True)
    model_number = models.CharField(max_length=120, blank=True)
    unit_of_measure = models.CharField(max_length=40, default='unit')
    quantity_ordered = models.PositiveIntegerField()
    quantity_received = models.PositiveIntegerField(default=0)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    @property
    def line_total(self):
        return self.unit_price * self.quantity_ordered

    @property
    def quantity_remaining(self):
        return max(0, self.quantity_ordered - self.quantity_received)

    def __str__(self):
        return f"{self.purchase_order.code}: {self.item_name} ({self.quantity_received}/{self.quantity_ordered})"


class SupplierInvoice(models.Model):
    """Three-Way Matching (PO <-> GRN Received Value <-> Supplier Invoice) & Payment Tracking."""

    class MatchStatus(models.TextChoices):
        MATCHED = 'matched', '3-Way Matched'
        VARIANCE = 'variance', 'Amount / Qty Variance'
        PENDING_GRN = 'pending_grn', 'Awaiting Delivery (GRN)'

    class PaymentStatus(models.TextChoices):
        UNPAID = 'unpaid', 'Unpaid'
        PARTIAL = 'partial', 'Partially Paid'
        PAID = 'paid', 'Paid'

    invoice_number = models.CharField(max_length=100)
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='invoices')
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='invoices')
    grn = models.ForeignKey(
        'receiving.GoodsReceivedNote',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices',
    )

    po_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    received_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    invoice_amount = models.DecimalField(max_digits=12, decimal_places=2)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    match_status = models.CharField(max_length=20, choices=MatchStatus.choices, default=MatchStatus.PENDING_GRN)
    payment_status = models.CharField(max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)

    invoice_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_reference = models.CharField(max_length=120, blank=True)
    invoice_file = models.FileField(upload_to='supplier_invoices/', null=True, blank=True)
    notes = models.TextField(blank=True)

    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='invoices_recorded',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoices_paid_by',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('supplier', 'invoice_number')
        ordering = ['-created_at']

    @property
    def balance_due(self):
        return max(Decimal('0.00'), self.invoice_amount - self.amount_paid)

    @property
    def variance_amount(self):
        return self.invoice_amount - self.received_amount

    def evaluate_three_way_match(self):
        self.po_amount = self.purchase_order.total_amount
        received_val = sum(
            (i.unit_price * i.quantity_received for i in self.purchase_order.items.all()),
            Decimal('0.00'),
        )
        self.received_amount = received_val
        if received_val == 0:
            self.match_status = self.MatchStatus.PENDING_GRN
        elif abs(self.invoice_amount - received_val) <= Decimal('0.01'):
            self.match_status = self.MatchStatus.MATCHED
        else:
            self.match_status = self.MatchStatus.VARIANCE

    def __str__(self):
        return f"INV {self.invoice_number} ({self.purchase_order.code})"
