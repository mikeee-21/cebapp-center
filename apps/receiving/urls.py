from django.urls import path

from . import views

app_name = 'receiving'

urlpatterns = [
    path('deliveries/', views.delivery_list_view, name='delivery_list'),
    path('inspect/<int:po_id>/', views.inspect_po_view, name='inspect_po'),
    path('inspect/<int:po_id>/submit/', views.inspect_po_submit_api, name='inspect_po_submit'),
    path('grn/', views.grn_list_view, name='grn_list'),
    path('grn/<int:grn_id>/', views.grn_detail_view, name='grn_detail'),
    path('returns/', views.return_list_view, name='return_list'),
    path('returns/<int:return_id>/update/', views.return_update_api, name='return_update'),
]
