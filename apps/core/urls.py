from django.urls import path

from . import views

app_name = 'core'

urlpatterns = [
    path('', views.dashboard_view, name='dashboard'),
    path('notifications/', views.notifications_view, name='notifications'),
    path('notifications/mark-all-read/', views.notifications_mark_all_read_api, name='notifications_mark_all_read'),
    path('audit-logs/', views.audit_logs_view, name='audit_logs'),
    path('audit-logs/export-csv/', views.export_audit_logs_csv, name='export_audit_logs_csv'),
]
