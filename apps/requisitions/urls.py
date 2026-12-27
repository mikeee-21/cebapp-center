from django.urls import path

from . import views

app_name = 'requisitions'

urlpatterns = [
    # Purchase Requisitions (PR -> Purchasing)
    path('', views.pr_list_view, name='list'),
    path('create/', views.pr_create_view, name='create'),
    path('create/submit/', views.pr_create_api, name='create_api'),
    path('<int:pr_id>/', views.pr_detail_view, name='detail'),
    path('<int:pr_id>/return/', views.pr_return_api, name='return_api'),
    path('<int:pr_id>/resubmit/', views.pr_resubmit_api, name='resubmit_api'),
    # Internal Item Requests (Any Dept -> Inventory Release or Convert to PR)
    path('internal/', views.item_request_list_view, name='item_request_list'),
    path('internal/create/', views.item_request_create_view, name='item_request_create'),
    path('internal/create/submit/', views.item_request_create_api, name='item_request_create_api'),
    path('internal/<int:req_id>/', views.item_request_detail_view, name='item_request_detail'),
    path('internal/<int:req_id>/issue/', views.item_request_issue_api, name='item_request_issue'),
    path('internal/<int:req_id>/convert-pr/', views.item_request_convert_pr_api, name='item_request_convert_pr'),
    path('internal/<int:req_id>/decline/', views.item_request_decline_api, name='item_request_decline'),
]
