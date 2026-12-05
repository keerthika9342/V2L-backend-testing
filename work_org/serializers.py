from rest_framework import serializers
from .models import (
    SkillCategory, UserSkill, OrgCategory,
    Organisation, OrgApprovalLog, OrgPost, JobApplication
)


# ── Skills ─────────────────────────────────────────────────────────────────

class SkillCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model  = SkillCategory
        fields = ['id', 'name', 'is_active', 'created_at']


class UserSkillSerializer(serializers.ModelSerializer):
    skill_name = serializers.CharField(source='skill.name', read_only=True)
    user_name  = serializers.CharField(source='user.full_name', read_only=True)
    user_role  = serializers.CharField(source='user.role', read_only=True)
    profile_photo = serializers.SerializerMethodField()
    area_name  = serializers.SerializerMethodField()
    pin_code   = serializers.SerializerMethodField()

    class Meta:
        model  = UserSkill
        fields = [
            'id', 'user', 'user_name', 'user_role', 'profile_photo',
            'area_name', 'pin_code', 'skill', 'skill_name',
            'description', 'added_at',
        ]
        read_only_fields = ['user']

    def get_profile_photo(self, obj):
        request = self.context.get('request')
        if obj.user.profile_photo and request:
            return request.build_absolute_uri(obj.user.profile_photo.url)
        return None

    def get_area_name(self, obj):
        return obj.user.area.name if obj.user.area else None

    def get_pin_code(self, obj):
        return obj.user.area.pin_code if obj.user.area else None


# ── Org categories ─────────────────────────────────────────────────────────

class OrgCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model  = OrgCategory
        fields = ['id', 'name', 'is_active', 'created_at']


# ── Approval log ───────────────────────────────────────────────────────────

class OrgApprovalLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.CharField(source='actor.full_name', read_only=True)
    actor_role = serializers.CharField(source='actor.role', read_only=True)

    class Meta:
        model  = OrgApprovalLog
        fields = ['id', 'actor', 'actor_name', 'actor_role', 'action', 'note', 'acted_at']


# ── Organisation ───────────────────────────────────────────────────────────

class OrganisationSerializer(serializers.ModelSerializer):
    owner_name         = serializers.CharField(source='owner.full_name', read_only=True)
    category_name      = serializers.CharField(source='category.name', read_only=True)
    area_name          = serializers.CharField(source='area.name', read_only=True)
    area_pin_code      = serializers.CharField(source='area.pin_code', read_only=True)
    current_approver_name = serializers.SerializerMethodField()
    approval_logs      = OrgApprovalLogSerializer(many=True, read_only=True)
    logo_url           = serializers.SerializerMethodField()

    class Meta:
        model  = Organisation
        fields = [
            'id', 'owner', 'owner_name',
            'name', 'category', 'category_name',
            'description', 'logo', 'logo_url',
            'website', 'email', 'phone', 'address',
            'area', 'area_name', 'area_pin_code',
            'status', 'current_approver', 'current_approver_name',
            'rejection_reason', 'approved_at', 'rejected_at',
            'is_active', 'created_at', 'updated_at',
            'approval_logs',
        ]
        read_only_fields = [
            'owner', 'status', 'current_approver',
            'rejection_reason', 'approved_at', 'rejected_at',
        ]

    def get_current_approver_name(self, obj):
        if obj.current_approver:
            return obj.current_approver.full_name
        return None

    def get_logo_url(self, obj):
        request = self.context.get('request')
        if obj.logo and request:
            return request.build_absolute_uri(obj.logo.url)
        return None


class OrganisationCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Organisation
        fields = [
            'name', 'category', 'description', 'logo',
            'website', 'email', 'phone', 'address', 'area',
        ]


# ── Org Post ───────────────────────────────────────────────────────────────

class OrgPostSerializer(serializers.ModelSerializer):
    organisation_name = serializers.CharField(source='organisation.name', read_only=True)
    org_logo          = serializers.SerializerMethodField()
    target_area_names = serializers.SerializerMethodField()
    image_url         = serializers.SerializerMethodField()
    application_count = serializers.SerializerMethodField()

    class Meta:
        model  = OrgPost
        fields = [
            'id', 'organisation', 'organisation_name', 'org_logo',
            'post_type', 'title', 'content', 'image', 'image_url',
            'zone_type', 'target_areas', 'target_area_names',
            'is_edited', 'last_edited_at',
            'is_active', 'created_at',
            'application_count',
        ]
        read_only_fields = ['organisation', 'is_edited', 'last_edited_at']

    def get_org_logo(self, obj):
        request = self.context.get('request')
        if obj.organisation.logo and request:
            return request.build_absolute_uri(obj.organisation.logo.url)
        return None

    def get_target_area_names(self, obj):
        return list(obj.target_areas.values_list('name', flat=True))

    def get_image_url(self, obj):
        request = self.context.get('request')
        if obj.image and request:
            return request.build_absolute_uri(obj.image.url)
        return None

    def get_application_count(self, obj):
        if obj.post_type == 'job':
            return obj.applications.count()
        return None


# ── Job Application ────────────────────────────────────────────────────────

class JobApplicationSerializer(serializers.ModelSerializer):
    applicant_name  = serializers.CharField(source='applicant.full_name', read_only=True)
    applicant_role  = serializers.CharField(source='applicant.role', read_only=True)
    post_title      = serializers.CharField(source='post.title', read_only=True)
    org_name        = serializers.CharField(source='post.organisation.name', read_only=True)
    resume_url      = serializers.SerializerMethodField()

    class Meta:
        model  = JobApplication
        fields = [
            'id', 'post', 'post_title', 'org_name',
            'applicant', 'applicant_name', 'applicant_role',
            'full_name', 'email', 'mobile', 'cover_note',
            'resume', 'resume_url',
            'status', 'applied_at',
        ]
        read_only_fields = ['post', 'applicant', 'status']

    def get_resume_url(self, obj):
        request = self.context.get('request')
        if obj.resume and request:
            return request.build_absolute_uri(obj.resume.url)
        return None

    def validate_resume(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value)
        return value
