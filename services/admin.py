from django.contrib import admin
from .models import Department, Service

@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_active')

@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'department', 'sla_days', 'is_active')
    list_filter = ('department',)
