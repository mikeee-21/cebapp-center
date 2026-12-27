from django.contrib import admin

from .models import (
    CanvassBatch,
    CanvassQuote,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    SupplierCategory,
    SupplierInvoice,
)


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ('name', 'contact_person', 'email', 'business_type', 'is_active')
    list_filter = ('is_active', 'business_type')
    search_fields = ('name', 'contact_person', 'email')


@admin.register(SupplierCategory)
class SupplierCategoryAdmin(admin.ModelAdmin):
    list_display = ('supplier', 'category', 'best_rate')


@admin.register(CanvassBatch)
class CanvassBatchAdmin(admin.ModelAdmin):
    list_display = ('code', 'requisition', 'status', 'created_by', 'approved_by', 'created_at')
    list_filter = ('status',)


@admin.register(CanvassQuote)
class CanvassQuoteAdmin(admin.ModelAdmin):
    list_display = ('canvass_batch', 'requisition_item', 'supplier', 'unit_price', 'lead_time_days', 'is_selected')


class PurchaseOrderItemInline(admin.TabularInline):
    model = PurchaseOrderItem
    extra = 0


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ('code', 'supplier', 'requisition', 'status', 'expected_delivery_date', 'created_at')
    list_filter = ('status', 'supplier')
    inlines = [PurchaseOrderItemInline]


@admin.register(SupplierInvoice)
class SupplierInvoiceAdmin(admin.ModelAdmin):
    list_display = ('invoice_number', 'supplier', 'purchase_order', 'invoice_amount', 'received_amount', 'match_status', 'payment_status', 'due_date')
    list_filter = ('match_status', 'payment_status')
    search_fields = ('invoice_number', 'purchase_order__code', 'supplier__name')
