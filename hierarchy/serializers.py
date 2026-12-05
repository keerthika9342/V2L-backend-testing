from rest_framework import serializers
from .models import (
    LeaderLevel, LeaderLevelPermission, LeaderProfile,
    PromotionRequest, MemberTransferLog, TicketProgressUpdate
)
from accounts.serializers import UserLiteSerializer


class LeaderLevelPermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaderLevelPermission
        fields = ('id', 'module', 'can_view', 'can_create', 'can_edit',
                  'can_delete', 'can_reject', 'can_approve', 'updated_at')
        read_only_fields = ('id', 'updated_at')


class LeaderLevelSerializer(serializers.ModelSerializer):
    permissions = LeaderLevelPermissionSerializer(many=True, read_only=True)
    parent_level_name = serializers.CharField(
        source='parent_level.name', read_only=True
    )
    leader_count = serializers.SerializerMethodField()

    class Meta:
        model = LeaderLevel
        fields = (
            'id', 'name', 'short_name', 'level_order', 'member_threshold',
            'parent_level', 'parent_level_name', 'color',
            'is_active', 'created_at', 'permissions', 'leader_count'
        )
        read_only_fields = ('id', 'created_at')

    def get_leader_count(self, obj):
        return obj.leaders.filter(is_active=True).count()


class LeaderLevelLiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaderLevel
        fields = ('id', 'name', 'short_name', 'level_order', 'color', 'member_threshold')


class LeaderProfileSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    user_mobile = serializers.CharField(source='user.mobile', read_only=True)
    user_referral_token = serializers.CharField(
        source='user.referral_token', read_only=True
    )
    area_name = serializers.CharField(source='user.area.name', read_only=True)
    leader_level_name = serializers.CharField(
        source='leader_level.name', read_only=True
    )
    leader_level_color = serializers.CharField(
        source='leader_level.color', read_only=True
    )
    parent_leader_name = serializers.CharField(
        source='parent_leader.user.full_name', read_only=True
    )
    member_count = serializers.SerializerMethodField()
    promotion_due = serializers.SerializerMethodField()

    class Meta:
        model = LeaderProfile
        fields = (
            'id', 'user', 'user_name', 'user_email', 'user_mobile',
            'user_referral_token', 'area_name',
            'leader_level', 'leader_level_name', 'leader_level_color',
            'parent_leader', 'parent_leader_name',
            'personal_stars', 'personal_tickets_rated',
            'performance_stars', 'member_count', 'promotion_due',
            'is_active', 'promoted_at', 'created_at',
        )
        read_only_fields = (
            'id', 'personal_stars', 'personal_tickets_rated',
            'performance_stars', 'created_at', 'promoted_at'
        )

    def get_member_count(self, obj):
        return obj.get_member_count()

    def get_promotion_due(self, obj):
        return obj.is_promotion_due()


class PromotionRequestSerializer(serializers.ModelSerializer):
    requesting_leader_name = serializers.CharField(
        source='requesting_leader.full_name', read_only=True
    )
    nominee_name = serializers.CharField(
        source='nominee.full_name', read_only=True
    )
    nominee_stars = serializers.IntegerField(
        source='nominee.star_count', read_only=True
    )
    suggested_nominee_name = serializers.CharField(
        source='suggested_nominee.full_name', read_only=True
    )
    target_level_name = serializers.CharField(
        source='target_level.name', read_only=True
    )
    approver_name = serializers.CharField(
        source='approver.full_name', read_only=True
    )
    members_to_transfer_detail = serializers.SerializerMethodField()

    class Meta:
        model = PromotionRequest
        fields = (
            'id', 'requesting_leader', 'requesting_leader_name',
            'nominee', 'nominee_name', 'nominee_stars',
            'suggested_nominee', 'suggested_nominee_name',
            'target_level', 'target_level_name',
            'approver', 'approver_name',
            'members_to_transfer', 'members_to_transfer_detail',
            'status', 'rejection_reason',
            'created_at', 'responded_at',
        )
        read_only_fields = (
            'id', 'approver', 'status', 'rejection_reason',
            'created_at', 'responded_at', 'suggested_nominee'
        )

    def get_members_to_transfer_detail(self, obj):
        return [
            {'id': u.id, 'full_name': u.full_name, 'star_count': u.star_count}
            for u in obj.members_to_transfer.all()
        ]


class TicketProgressUpdateSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source='author.full_name', read_only=True)
    author_role = serializers.CharField(source='author.role', read_only=True)

    class Meta:
        model = TicketProgressUpdate
        fields = (
            'id', 'ticket', 'author', 'author_name', 'author_role',
            'note', 'attachment', 'created_at'
        )
        read_only_fields = ('id', 'ticket', 'author', 'created_at')

    def validate_attachment(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value)
        return value


class ApprovalChainSerializer(serializers.Serializer):
    """Shows the full approval chain for a given leader level."""
    level_id = serializers.IntegerField(source='id')
    level_name = serializers.CharField(source='name')
    approver_chain = serializers.SerializerMethodField()

    def get_approver_chain(self, obj):
        chain = []
        current = obj.parent_level
        while current:
            chain.append({
                'id': current.id,
                'name': current.name,
                'level_order': current.level_order
            })
            current = current.parent_level
        chain.append({'id': None, 'name': 'Admin', 'level_order': 999})
        return chain