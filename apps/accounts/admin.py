from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import Department, User, UserSession


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active', 'created_at')
    search_fields = ('code', 'name')


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'full_name', 'email', 'role', 'department', 'is_active')
    list_filter = ('role', 'department', 'is_active')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('ERP Assignment', {'fields': ('middle_name', 'phone', 'role', 'department')}),
    )


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    list_display = ('user', 'status', 'ip_address', 'login_time', 'logout_time')
    list_filter = ('status',)
