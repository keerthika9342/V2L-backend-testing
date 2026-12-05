from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import User

@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('email', 'full_name', 'role', 'area', 'is_active', 'date_joined')
    list_filter = ('role', 'is_active', 'gender', 'blood_group')
    search_fields = ('email', 'full_name', 'mobile', 'referral_code')
    ordering = ('-date_joined',)
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Personal', {'fields': ('full_name', 'mobile', 'age', 'dob', 'gender', 'blood_group', 'profile_photo', 'id_proof')}),
        ('Address', {'fields': ('area', 'street', 'address', 'primary_contact')}),
        ('Role & Referral', {'fields': ('role', 'referral_code', 'referred_by')}),
        ('Status', {'fields': ('is_active', 'is_staff', 'is_superuser', 'inactive_reason')}),
        ('Stats', {'fields': ('star_count', 'tickets_rated')}),
    )
    add_fieldsets = (
        (None, {'classes': ('wide',), 'fields': ('email', 'full_name', 'mobile', 'role', 'password1', 'password2')}),
    )
