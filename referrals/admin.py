from django.contrib import admin
from .models import ReferralRequest, NavbarPermission

@admin.register(ReferralRequest)
class ReferralRequestAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'email', 'referrer', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('full_name', 'email')

@admin.register(NavbarPermission)
class NavbarPermissionAdmin(admin.ModelAdmin):
    list_display = ('role', 'tab_key', 'can_view', 'can_create', 'can_edit', 'can_delete')
    list_filter = ('role',)
