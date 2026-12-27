from django.urls import path

from . import views

app_name = 'inventory'

urlpatterns = [
    path('', views.item_list_view, name='item_list'),
    path('create/', views.item_create_api, name='item_create'),
    path('<int:item_id>/update/', views.item_update_api, name='item_update'),
    path('<int:item_id>/toggle-archive/', views.item_toggle_archive_api, name='item_toggle_archive'),
    path('archived/', views.archived_list_view, name='archived'),
    path('pricing/', views.pricing_view, name='pricing'),
    path('pricing/<int:item_id>/update/', views.pricing_update_api, name='pricing_update'),
    path('stock-out/', views.stock_out_view, name='stock_out'),
    path('stock-out/process/', views.stock_out_process_api, name='stock_out_process'),
    path('reports/', views.reports_view, name='reports'),
    path('reports/export-valuation/', views.export_valuation_csv, name='export_valuation_csv'),
    path('reports/export-movements/', views.export_movements_csv, name='export_movements_csv'),
    path('categories/create/', views.category_create_api, name='category_create'),
    # Physical Cycle Count & Stock Adjustments (Management Approved)
    path('adjustments/', views.adjustment_list_view, name='adjustment_list'),
    path('adjustments/create/', views.adjustment_create_api, name='adjustment_create'),
    path('adjustments/<int:adj_id>/review/', views.adjustment_review_api, name='adjustment_review'),
    # Serial Number & Warranty Registry
    path('units/', views.unit_list_view, name='unit_list'),
    path('units/register/', views.unit_register_api, name='unit_register'),
    path('units/<int:unit_id>/update/', views.unit_update_api, name='unit_update'),
]
