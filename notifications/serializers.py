from rest_framework import serializers
from .models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    ticket_title = serializers.CharField(source='ticket.title', read_only=True)
    esevai_application_number = serializers.CharField(
        source='esevai_application.application_number', read_only=True
    )
    # Lets the "New Team Challenge" notification render Accept/Reject
    # buttons inline, and know when they're no longer actionable (already
    # responded to, from this device or another).
    challenge_opponent_status = serializers.CharField(
        source='challenge_request.opponent_status', read_only=True, default=None
    )

    class Meta:
        model = Notification
        fields = (
            'id', 'notification_type', 'title', 'message',
            'is_read', 'ticket', 'ticket_title',
            'referral_request', 'esevai_application', 'esevai_application_number',
            'challenge_request', 'challenge_opponent_status',
            'created_at',
        )
        read_only_fields = fields
