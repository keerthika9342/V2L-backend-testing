from rest_framework import serializers
from django.utils import timezone
from .models import Ticket, TicketMemberRequest, TicketExtensionRequest, TicketWithdrawalRequest
from accounts.serializers import UserLiteSerializer
from services.serializers import ServiceSerializer


class TicketListSerializer(serializers.ModelSerializer):
    raised_by_name = serializers.CharField(source='raised_by.full_name', read_only=True)
    assigned_member_name = serializers.CharField(source='assigned_member.full_name', read_only=True)
    leader_name = serializers.CharField(source='leader.full_name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)
    department_name = serializers.CharField(source='service.department.name', read_only=True)
    area_name = serializers.CharField(source='area.name', read_only=True)
    is_overdue = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = (
            'id', 'title', 'status', 'raiser_role', 'raised_for',
            'raised_by', 'raised_by_name',
            'leader', 'leader_name',
            'assigned_member', 'assigned_member_name',
            'service', 'service_name', 'department_name',
            'area', 'area_name',
            'created_at', 'published_at', 'sla_deadline',
            'is_overdue', 'rating',
        )

    def get_is_overdue(self, obj):
        return obj.is_overdue()


class TicketProgressUpdateSerializer(serializers.Serializer):
    """Inline progress update for ticket detail."""
    id = serializers.IntegerField()
    author_id = serializers.IntegerField(source='author.id')
    author_name = serializers.CharField(source='author.full_name')
    author_role = serializers.CharField(source='author.role')
    note = serializers.CharField()
    attachment = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_attachment(self, obj):
        if not obj.attachment:
            return None
        request = self.context.get('request')
        if request:
            return request.build_absolute_uri(obj.attachment.url)
        return obj.attachment.url


class TicketDetailSerializer(serializers.ModelSerializer):
    raised_by = UserLiteSerializer(read_only=True)
    assigned_member = UserLiteSerializer(read_only=True)
    leader = UserLiteSerializer(read_only=True)
    service = ServiceSerializer(read_only=True)
    area_name = serializers.CharField(source='area.name', read_only=True)
    is_overdue = serializers.SerializerMethodField()
    member_requests_count = serializers.SerializerMethodField()
    proof_url = serializers.SerializerMethodField()
    resolution_proof_url = serializers.SerializerMethodField()
    progress_updates = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = '__all__'

    def get_is_overdue(self, obj):
        return obj.is_overdue()

    def get_member_requests_count(self, obj):
        return obj.member_requests.filter(status='pending').count()

    def get_proof_url(self, obj):
        if not obj.proof:
            return None
        request = self.context.get('request')
        if request:
            return request.build_absolute_uri(obj.proof.url)
        return obj.proof.url

    def get_resolution_proof_url(self, obj):
        if not obj.resolution_proof:
            return None
        request = self.context.get('request')
        if request:
            return request.build_absolute_uri(obj.resolution_proof.url)
        return obj.resolution_proof.url

    def get_progress_updates(self, obj):
        try:
            updates = obj.progress_updates.select_related('author').all()
            return TicketProgressUpdateSerializer(
                updates, many=True, context=self.context
            ).data
        except Exception:
            return []


class TicketCreateSerializer(serializers.ModelSerializer):
    proof = serializers.FileField(required=False, allow_null=True)
    raised_for = serializers.ChoiceField(choices=Ticket.SCOPE_CHOICES, required=False, default=Ticket.SCOPE_SELF)

    class Meta:
        model = Ticket
        fields = ('title', 'description', 'proof', 'service', 'area', 'raised_for')

    def validate_service(self, value):
        if not value.is_active:
            raise serializers.ValidationError('This service is currently inactive.')
        return value

    def validate_proof(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value)
        return value

    def validate_area(self, value):
        if not value.is_active:
            raise serializers.ValidationError('This area is currently inactive.')
        return value


class TicketRejectSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(required=True, min_length=10)


class TicketRateSerializer(serializers.Serializer):
    rating = serializers.IntegerField(required=True, min_value=-5, max_value=5)
    rating_comment = serializers.CharField(required=False, allow_blank=True)


class TicketResolutionSerializer(serializers.Serializer):
    resolution_note = serializers.CharField(required=True)
    resolution_proof = serializers.FileField(required=False)

    def validate_resolution_proof(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value)
        return value


class TicketMemberRequestSerializer(serializers.ModelSerializer):
    member = UserLiteSerializer(read_only=True)
    ticket_title = serializers.CharField(source='ticket.title', read_only=True)

    class Meta:
        model = TicketMemberRequest
        fields = ('id', 'ticket', 'ticket_title', 'member', 'status', 'requested_at')
        read_only_fields = ('id', 'member', 'status', 'requested_at')


class TicketExtensionRequestSerializer(serializers.ModelSerializer):
    member_name = serializers.CharField(source='member.full_name', read_only=True)

    class Meta:
        model = TicketExtensionRequest
        fields = ('id', 'ticket', 'member', 'member_name', 'reason', 'extra_days', 'status', 'requested_at', 'responded_at')
        read_only_fields = ('id', 'ticket', 'member', 'status', 'requested_at', 'responded_at')


class TicketWithdrawalRequestSerializer(serializers.ModelSerializer):
    member_name = serializers.CharField(source='member.full_name', read_only=True)

    class Meta:
        model = TicketWithdrawalRequest
        fields = ('id', 'ticket', 'member', 'member_name', 'reason', 'status', 'leader_response_reason', 'requested_at', 'responded_at')
        read_only_fields = ('id', 'ticket', 'member', 'status', 'leader_response_reason', 'requested_at', 'responded_at')


class WithdrawalResponseSerializer(serializers.Serializer):
    STATUS_CHOICES = [
        ('allowed_no_penalty', 'Allowed — No Star Penalty'),
        ('allowed_with_penalty', 'Allowed — With Star Penalty'),
        ('rejected', 'Rejected'),
    ]
    status = serializers.ChoiceField(choices=STATUS_CHOICES, required=True)
    leader_response_reason = serializers.CharField(required=True, min_length=5)


class ExtensionResponseSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=['approved', 'rejected'], required=True)
    extra_days = serializers.IntegerField(required=False, min_value=1)