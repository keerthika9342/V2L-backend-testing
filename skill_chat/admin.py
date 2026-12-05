from django.contrib import admin
from .models import SkillChatRoom, ChatMessage, WorkReview


class ChatMessageInline(admin.TabularInline):
    model      = ChatMessage
    extra      = 0
    readonly_fields = ['sender', 'text', 'file', 'file_type', 'sent_at']
    can_delete = False


@admin.register(SkillChatRoom)
class SkillChatRoomAdmin(admin.ModelAdmin):
    list_display  = ['hirer', 'skill_user', 'skill', 'status', 'created_at']
    list_filter   = ['status']
    search_fields = ['hirer__full_name', 'skill_user__full_name']
    inlines       = [ChatMessageInline]
    readonly_fields = ['created_at', 'updated_at']


@admin.register(WorkReview)
class WorkReviewAdmin(admin.ModelAdmin):
    list_display  = ['reviewer', 'reviewed_user', 'rating', 'charge_amount', 'created_at']
    list_filter   = ['rating']
    search_fields = ['reviewer__full_name', 'reviewed_user__full_name']