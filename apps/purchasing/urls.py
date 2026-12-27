from django.urls import path

from . import views

app_name = 'purchasing'

urlpatterns = [
    # Suppliers
    path('suppliers/', views.supplier_list_view, name='supplier_list'),
    path('suppliers/create/', views.supplier_create_api, name='supplier_create'),
    path('suppliers/<int:supplier_id>/update/', views.supplier_update_api, name='supplier_update'),
    path('suppliers/<int:supplier_id>/toggle/', views.supplier_toggle_api, name='supplier_toggle'),
    # Canvassing (RFQ)
    path('canvass/', views.canvass_list_view, name='canvass_list'),
    path('canvass/create/<int:pr_id>/', views.canvass_create_api, name='canvass_create'),
    path('canvass/<int:batch_id>/', views.canvass_detail_view, name='canvass_detail'),
    path('canvass/<int:batch_id>/add-supplier/', views.canvass_add_supplier_api, name='canvass_add_supplier'),
    path('canvass/<int:batch_id>/save-quote/', views.canvass_save_quote_api, name='canvass_save_quote'),
    path('canvass/<int:batch_id>/submit/', views.canvass_submit_api, name='canvass_submit'),
    path('canvass/<int:batch_id>/email-suppliers/', views.canvass_email_suppliers_api, name='canvass_email_suppliers'),
    # Consolidated Top Management Approval
    path('approvals/', views.approval_queue_view, name='approval_queue'),
    path('approvals/<int:batch_id>/', views.approval_detail_view, name='approval_detail'),
    path('approvals/<int:batch_id>/approve/', views.approval_approve_api, name='approval_approve'),
    path('approvals/<int:batch_id>/reject/', views.approval_reject_api, name='approval_reject'),
    # Purchase Orders
    path('orders/', views.po_list_view, name='po_list'),
    path('orders/export-csv/', views.export_po_csv, name='export_po_csv'),
    path('orders/<int:po_id>/', views.po_detail_view, name='po_detail'),
    path('orders/<int:po_id>/status/', views.po_update_status_api, name='po_update_status'),
    path('orders/<int:po_id>/email-supplier/', views.po_email_supplier_api, name='po_email_supplier'),
    # Supplier Invoicing & Three-Way Matching
    path('invoices/', views.invoice_list_view, name='invoice_list'),
    path('invoices/create/', views.invoice_create_api, name='invoice_create'),
    path('invoices/<int:invoice_id>/pay/', views.invoice_record_payment_api, name='invoice_pay'),
]
