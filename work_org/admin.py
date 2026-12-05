from django.contrib import admin
from .models import (
    SkillCategory, UserSkill, OrgCategory,
    Organisation, OrgApprovalLog, OrgPost, JobApplication
)


@admin.register(SkillCategory)
class SkillCategoryAdmin(admin.ModelAdmin):
    list_display  = ['name', 'is_active', 'created_at']
    list_filter   = ['is_active']
    search_fields = ['name']


@admin.register(UserSkill)
class UserSkillAdmin(admin.ModelAdmin):
    list_display  = ['user', 'skill', 'added_at']
    list_filter   = ['skill']
    search_fields = ['user__full_name', 'skill__name']
    raw_id_fields = ['user']


@admin.register(OrgCategory)
class OrgCategoryAdmin(admin.ModelAdmin):
    list_display  = ['name', 'is_active', 'created_at']
    list_filter   = ['is_active']
    search_fields = ['name']


class OrgApprovalLogInline(admin.TabularInline):
    model  = OrgApprovalLog
    extra  = 0
    readonly_fields = ['actor', 'action', 'note', 'acted_at']
    can_delete = False


@admin.register(Organisation)
class OrganisationAdmin(admin.ModelAdmin):
    list_display  = ['name', 'owner', 'category', 'status', 'current_approver', 'created_at']
    list_filter   = ['status', 'category', 'is_active']
    search_fields = ['name', 'owner__full_name']
    raw_id_fields = ['owner', 'current_approver', 'area']
    inlines       = [OrgApprovalLogInline]
    readonly_fields = ['approved_at', 'rejected_at']


@admin.register(OrgPost)
class OrgPostAdmin(admin.ModelAdmin):
    list_display  = ['title', 'organisation', 'post_type', 'zone_type', 'is_edited', 'created_at']
    list_filter   = ['post_type', 'zone_type', 'is_active']
    search_fields = ['title', 'organisation__name']
    filter_horizontal = ['target_areas']


@admin.register(JobApplication)
class JobApplicationAdmin(admin.ModelAdmin):
    list_display  = ['applicant', 'post', 'status', 'applied_at']
    list_filter   = ['status']
    search_fields = ['applicant__full_name', 'post__title']
    raw_id_fields = ['applicant', 'post']
