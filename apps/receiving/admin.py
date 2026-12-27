from django.contrib import admin

from .models import Delivery, DeliveryItem, GoodsReceivedNote, ReturnCase, ReturnItem


class DeliveryItemInline(admin.TabularInline):
    model = DeliveryItem
    extra = 0


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    list_display = ('code', 'purchase_order', 'supplier_dr_number', 'status', 'has_discrepancy', 'received_by', 'received_at')
    list_filter = ('status', 'has_discrepancy')
    inlines = [DeliveryItemInline]


@admin.register(GoodsReceivedNote)
class GoodsReceivedNoteAdmin(admin.ModelAdmin):
    list_display = ('code', 'delivery', 'grn_type', 'stocked_in', 'issued_by', 'created_at')
    list_filter = ('grn_type', 'stocked_in')


class ReturnItemInline(admin.TabularInline):
    model = ReturnItem
    extra = 0


@admin.register(ReturnCase)
class ReturnCaseAdmin(admin.ModelAdmin):
    list_display = ('code', 'supplier', 'purchase_order', 'status', 'initiated_by', 'created_at')
    list_filter = ('status',)
    inlines = [ReturnItemInline]
