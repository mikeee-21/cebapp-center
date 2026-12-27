from django.contrib import admin

from .models import Notification, SystemActionLog


@admin.register(SystemActionLog)
class SystemActionLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'module', 'action', 'record_ref', 'user')
    list_filter = ('module', 'action')
    search_fields = ('record_ref', 'description')


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'level', 'module', 'recipient', 'is_read')
    list_filter = ('level', 'module', 'is_read')
