from django.contrib import admin

from .models import ItemRequest, ItemRequestLine, PurchaseRequisition, PurchaseRequisitionItem


class PurchaseRequisitionItemInline(admin.TabularInline):
    model = PurchaseRequisitionItem
    extra = 0


@admin.register(PurchaseRequisition)
class PurchaseRequisitionAdmin(admin.ModelAdmin):
    list_display = ('code', 'title', 'priority', 'status', 'requested_by', 'created_at')
    list_filter = ('status', 'priority')
    search_fields = ('code', 'title')
    inlines = [PurchaseRequisitionItemInline]


class ItemRequestLineInline(admin.TabularInline):
    model = ItemRequestLine
    extra = 0


@admin.register(ItemRequest)
class ItemRequestAdmin(admin.ModelAdmin):
    list_display = ('code', 'purpose', 'priority', 'status', 'requested_by', 'requesting_department', 'created_at')
    list_filter = ('status', 'priority')
    search_fields = ('code', 'purpose')
    inlines = [ItemRequestLineInline]
