from decimal import Decimal

from django.conf import settings
from django.db import models


class ItemCategory(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = 'Item Categories'
        ordering = ['name']

    def __str__(self):
        return self.name


class InventoryItem(models.Model):
    sku = models.CharField(max_length=60, unique=True)
    name = models.CharField(max_length=255)
    brand = models.CharField(max_length=120, blank=True)
    model_number = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    unit_of_measure = models.CharField(max_length=40, default='unit')
    category = models.ForeignKey(
        ItemCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='items',
    )

    current_stock = models.PositiveIntegerField(default=0)
    reorder_level = models.PositiveIntegerField(default=5)
    max_stock_level = models.PositiveIntegerField(default=50)

    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'brand', 'model_number']

    @property
    def stock_status(self):
        if self.current_stock == 0:
            return 'out_of_stock'
        if self.current_stock <= self.reorder_level:
            return 'low_stock'
        if self.current_stock >= self.max_stock_level:
            return 'over_stock'
        return 'normal'

    @property
    def stock_status_label(self):
        return {
            'out_of_stock': 'Out of Stock',
            'low_stock': 'Low Stock',
            'over_stock': 'Over Stock',
            'normal': 'In Stock',
        }[self.stock_status]

    @property
    def total_cost_value(self):
        return self.cost_price * self.current_stock

    @property
    def total_sales_value(self):
        return self.selling_price * self.current_stock

    @property
    def profit_per_unit(self):
        return self.selling_price - self.cost_price

    @property
    def profit_margin_pct(self):
        if self.cost_price > 0 and self.selling_price > 0:
            return ((self.selling_price - self.cost_price) / self.cost_price) * Decimal('100')
        return Decimal('0.00')

    @property
    def suggested_reorder_qty(self):
        gap = max(self.max_stock_level // 2, self.reorder_level * 2) - self.current_stock
        return max(gap, 5)

    def __str__(self):
        parts = [self.sku, self.name]
        if self.brand:
            parts.append(self.brand)
        if self.model_number:
            parts.append(self.model_number)
        return ' - '.join(parts)


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        STOCK_IN = 'stock_in', 'Stock In (Receiving)'
        STOCK_OUT = 'stock_out', 'Stock Out / Issuance'
        RETURN_OUT = 'return_out', 'Supplier Return'
        ADJUSTMENT = 'adjustment', 'Stock Adjustment'

    class IssuanceReason(models.TextChoices):
        SALES = 'sales', 'Sales Fulfillment'
        SHOWROOM = 'showroom', 'Showroom Display'
        BRANCH_TRANSFER = 'branch_transfer', 'Branch Transfer'
        INTERNAL_USE = 'internal_use', 'Internal Office Use'
        DAMAGED = 'damaged', 'Damaged / Write-Off'
        RECEIVING = 'receiving', 'Supplier Delivery Receiving'
        RETURN_SUPPLIER = 'return_supplier', 'Returned to Supplier'
        OPENING = 'opening', 'Opening / Initial Balance'

    reference_code = models.CharField(max_length=80)
    item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='movements')
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    reason = models.CharField(max_length=30, choices=IssuanceReason.choices, default=IssuanceReason.SALES)
    qty_in = models.PositiveIntegerField(default=0)
    qty_out = models.PositiveIntegerField(default=0)
    balance_after = models.PositiveIntegerField(default=0)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    recipient_label = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stock_movements',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.reference_code} | {self.item.sku} (+{self.qty_in}/-{self.qty_out})"


class StockAdjustment(models.Model):
    """Physical cycle-count / stock variance request requiring Top Management approval."""

    class Reason(models.TextChoices):
        CYCLE_COUNT = 'cycle_count', 'Physical Cycle Count Variance'
        DAMAGED = 'damaged', 'Damaged / Obsolete Write-Off'
        SHRINKAGE = 'shrinkage', 'Missing / Shrinkage'
        FOUND_STOCK = 'found_stock', 'Unrecorded / Found Stock'
        DATA_CORRECTION = 'data_correction', 'Opening / Clerical Correction'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending Management Approval'
        APPROVED = 'approved', 'Approved & Applied'
        REJECTED = 'rejected', 'Rejected'

    code = models.CharField(max_length=40, unique=True)
    item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='adjustments')
    system_qty = models.PositiveIntegerField()
    counted_qty = models.PositiveIntegerField()
    variance = models.IntegerField(help_text='counted_qty - system_qty')
    reason = models.CharField(max_length=30, choices=Reason.choices, default=Reason.CYCLE_COUNT)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='stock_adjustments_submitted',
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stock_adjustments_reviewed',
    )
    review_notes = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        sign = '+' if self.variance > 0 else ''
        return f"{self.code} | {self.item.sku} ({sign}{self.variance})"


class ApplianceUnit(models.Model):
    """Per-unit serial number & supplier warranty registry for big-ticket appliances."""

    class Status(models.TextChoices):
        IN_STOCK = 'in_stock', 'In Warehouse Stock'
        SOLD = 'sold', 'Sold to Customer'
        ISSUED_INTERNAL = 'issued_internal', 'Issued Internally'
        DEFECTIVE_RETURN = 'defective_return', 'Defective / Returned'
        WARRANTY_CLAIM = 'warranty_claim', 'Under Warranty Claim'

    serial_number = models.CharField(max_length=120, unique=True)
    item = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='units')
    supplier = models.ForeignKey(
        'purchasing.Supplier',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='appliance_units',
    )
    grn = models.ForeignKey(
        'receiving.GoodsReceivedNote',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='appliance_units',
    )
    received_date = models.DateField(null=True, blank=True)
    warranty_months = models.PositiveIntegerField(default=12)
    warranty_expiry_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.IN_STOCK)
    customer_or_recipient = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='units_registered',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_under_warranty(self):
        from django.utils import timezone
        return bool(self.warranty_expiry_date and self.warranty_expiry_date >= timezone.localdate())

    def __str__(self):
        return f"{self.serial_number} ({self.item.name})"
