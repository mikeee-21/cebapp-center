from django.contrib import admin

from .models import InventoryItem, ItemCategory, StockMovement


@admin.register(ItemCategory)
class ItemCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_active', 'created_at')
    search_fields = ('name',)


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ('sku', 'name', 'brand', 'model_number', 'category', 'current_stock', 'reorder_level', 'cost_price', 'selling_price', 'is_active')
    list_filter = ('category', 'is_active')
    search_fields = ('sku', 'name', 'brand', 'model_number')


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ('reference_code', 'item', 'movement_type', 'reason', 'qty_in', 'qty_out', 'balance_after', 'performed_by', 'created_at')
    list_filter = ('movement_type', 'reason')
    search_fields = ('reference_code', 'item__sku', 'item__name')
