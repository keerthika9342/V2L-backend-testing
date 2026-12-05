from rest_framework import serializers
from .models import SkillChatRoom, ChatMessage, WorkReview


class ChatMessageSerializer(serializers.ModelSerializer):
    sender_name   = serializers.CharField(source='sender.full_name', read_only=True)
    sender_role   = serializers.CharField(source='sender.role', read_only=True)
    file_url      = serializers.SerializerMethodField()

    class Meta:
        model  = ChatMessage
        fields = ['id', 'room', 'sender', 'sender_name', 'sender_role',
                  'text', 'file', 'file_url', 'file_type', 'sent_at']
        read_only_fields = ['sender', 'room', 'file_type']

    def get_file_url(self, obj):
        request = self.context.get('request')
        if obj.file and request:
            return request.build_absolute_uri(obj.file.url)
        return None

    def validate_file(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value, {'pdf', 'jpg', 'jpeg', 'png', 'webp'})
        return value


class WorkReviewSerializer(serializers.ModelSerializer):
    reviewer_name     = serializers.CharField(source='reviewer.full_name', read_only=True)
    reviewed_user_name = serializers.CharField(source='reviewed_user.full_name', read_only=True)

    class Meta:
        model  = WorkReview
        fields = ['id', 'room', 'reviewer', 'reviewer_name',
                  'reviewed_user', 'reviewed_user_name',
                  'rating', 'comment', 'charge_amount', 'created_at']
        read_only_fields = ['reviewer', 'reviewed_user', 'room']

    def validate_rating(self, value):
        if not (1 <= value <= 5):
            raise serializers.ValidationError('Rating must be between 1 and 5.')
        return value


class SkillChatRoomSerializer(serializers.ModelSerializer):
    hirer_name      = serializers.CharField(source='hirer.full_name', read_only=True)
    skill_user_name = serializers.CharField(source='skill_user.full_name', read_only=True)
    skill_name      = serializers.CharField(source='skill.name', read_only=True)
    last_message    = serializers.SerializerMethodField()
    review          = WorkReviewSerializer(read_only=True)
    unread_count    = serializers.SerializerMethodField()

    class Meta:
        model  = SkillChatRoom
        fields = ['id', 'hirer', 'hirer_name', 'skill_user', 'skill_user_name',
                  'skill', 'skill_name', 'status', 'last_message',
                  'review', 'unread_count', 'created_at', 'updated_at']
        read_only_fields = ['hirer', 'status']

    def get_last_message(self, obj):
        msg = obj.messages.last()
        if msg:
            return {'text': msg.text or '[file]', 'sent_at': msg.sent_at, 'sender_name': msg.sender.full_name}
        return None

    def get_unread_count(self, obj):
        # Simple: count messages not from current user since last check
        request = self.context.get('request')
        if request:
            return obj.messages.exclude(sender=request.user).count()
        return 0