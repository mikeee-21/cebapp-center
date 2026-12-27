from django.conf import settings
from django.db import models


class SystemActionLog(models.Model):
    class Module(models.TextChoices):
        AUTH = 'AUTH', 'Authentication'
        USER = 'USER', 'User Management'
        INVENTORY = 'INVENTORY', 'Inventory'
        REQUISITION = 'REQUISITION', 'Purchase Requisition'
        CANVASS = 'CANVASS', 'Supplier Canvass'
        PO = 'PO', 'Purchase Order'
        RECEIVING = 'RECEIVING', 'Receiving & GRN'
        RETURN = 'RETURN', 'Supplier Return'
        SUPPLIER = 'SUPPLIER', 'Supplier Management'
        INVOICE = 'INVOICE', 'Supplier Invoicing'

    module = models.CharField(max_length=30, choices=Module.choices)
    action = models.CharField(max_length=50)
    record_id = models.PositiveIntegerField(null=True, blank=True)
    record_ref = models.CharField(max_length=100, blank=True)
    previous_status = models.CharField(max_length=50, blank=True)
    new_status = models.CharField(max_length=50, blank=True)
    description = models.TextField()
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='action_logs',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.module}] {self.action} ({self.record_ref or self.record_id})"


class Notification(models.Model):
    class Level(models.TextChoices):
        INFO = 'info', 'Info'
        SUCCESS = 'success', 'Success'
        WARNING = 'warning', 'Warning'
        URGENT = 'urgent', 'Urgent'

    module = models.CharField(max_length=30, choices=SystemActionLog.Module.choices)
    record_ref = models.CharField(max_length=100, blank=True)
    link_url = models.CharField(max_length=255, blank=True)
    message = models.TextField()
    level = models.CharField(max_length=20, choices=Level.choices, default=Level.INFO)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='notifications',
    )
    recipient_role = models.CharField(max_length=30, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.level.upper()} - {self.message[:60]}"
