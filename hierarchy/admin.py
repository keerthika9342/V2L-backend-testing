from django.contrib import admin
from .models import (
    LeaderLevel, LeaderLevelPermission, LeaderProfile,
    PromotionRequest, MemberTransferLog, TicketProgressUpdate
)

@admin.register(LeaderLevel)
class LeaderLevelAdmin(admin.ModelAdmin):
    list_display = ('level_order', 'name', 'short_name', 'member_threshold', 'parent_level', 'is_active')
    list_editable = ('member_threshold', 'is_active')
    ordering = ('level_order',)

@admin.register(LeaderLevelPermission)
class LeaderLevelPermissionAdmin(admin.ModelAdmin):
    list_display = ('leader_level', 'module', 'can_view', 'can_create', 'can_edit', 'can_delete', 'can_reject', 'can_approve')
    list_filter = ('leader_level', 'module')
    list_editable = ('can_view', 'can_create', 'can_edit', 'can_delete', 'can_reject', 'can_approve')

@admin.register(LeaderProfile)
class LeaderProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'leader_level', 'parent_leader', 'personal_stars', 'performance_stars', 'is_active')
    list_filter = ('leader_level', 'is_active')
    search_fields = ('user__full_name',)

@admin.register(PromotionRequest)
class PromotionRequestAdmin(admin.ModelAdmin):
    list_display = ('requesting_leader', 'nominee', 'target_level', 'approver', 'status', 'created_at')
    list_filter = ('status', 'target_level')

admin.site.register(MemberTransferLog)
admin.site.register(TicketProgressUpdate)