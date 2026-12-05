from rest_framework import generics, views, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Q, Avg
from django.shortcuts import get_object_or_404

from .models import SkillChatRoom, ChatMessage, WorkReview
from .serializers import SkillChatRoomSerializer, ChatMessageSerializer, WorkReviewSerializer
from notifications.models import Notification
from notifications.utils import safe_notify


def notify(recipient, title, message):
    safe_notify(
        recipient=recipient,
        notification_type=Notification.TYPE_TICKET_PUBLISHED,
        title=title,
        message=message,
    )


class MyChatRoomsView(generics.ListAPIView):
    """GET /api/chat/rooms/ — all chat rooms for current user."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = SkillChatRoomSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role in ('admin', 'super_admin'):
            return SkillChatRoom.objects.select_related(
                'hirer', 'skill_user', 'skill', 'review'
            ).prefetch_related('messages')
        return SkillChatRoom.objects.filter(
            Q(hirer=user) | Q(skill_user=user)
        ).select_related('hirer', 'skill_user', 'skill', 'review').prefetch_related('messages')


class GetOrCreateChatRoomView(views.APIView):
    """
    POST /api/chat/rooms/get-or-create/
    Body: { skill_user: <id>, skill: <id> }
    Creates or retrieves a chat room between current user and skill person.
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        skill_user_id = request.data.get('skill_user')
        skill_id      = request.data.get('skill')

        if not skill_user_id:
            return Response({'detail': 'skill_user is required.'}, status=400)

        if str(skill_user_id) == str(request.user.id):
            return Response({'detail': 'You cannot chat with yourself.'}, status=400)

        from accounts.models import User
        skill_user = get_object_or_404(User, pk=skill_user_id)

        # Find an existing active (non-reviewed) room between these two users
        active_room = SkillChatRoom.objects.filter(
            hirer=request.user,
            skill_user=skill_user,
            skill_id=skill_id or None,
        ).exclude(status=SkillChatRoom.STATUS_REVIEWED).order_by('-updated_at').first()

        if active_room:
            room = active_room
            created = False
        else:
            # No active room — create a fresh one (previous work is done/reviewed)
            room = SkillChatRoom.objects.create(
                hirer=request.user,
                skill_user=skill_user,
                skill_id=skill_id or None,
            )
            created = True

        if created:
            notify(
                skill_user,
                f'{request.user.full_name} wants to chat',
                f'{request.user.full_name} started a chat with you about {room.skill.name if room.skill else "work"}.',
            )

        return Response(
            SkillChatRoomSerializer(room, context={'request': request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )


class ChatRoomDetailView(generics.RetrieveAPIView):
    """GET /api/chat/rooms/<pk>/"""
    permission_classes = (IsAuthenticated,)
    serializer_class   = SkillChatRoomSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role in ('admin', 'super_admin'):
            return SkillChatRoom.objects.all()
        return SkillChatRoom.objects.filter(Q(hirer=user) | Q(skill_user=user))


class ChatMessagesView(generics.ListCreateAPIView):
    """
    GET  /api/chat/rooms/<room_id>/messages/  — fetch messages (polling)
    POST /api/chat/rooms/<room_id>/messages/  — send a message
    Leaders/admin GET only.
    """
    permission_classes = (IsAuthenticated,)
    serializer_class   = ChatMessageSerializer

    def _get_room(self):
        user    = self.request.user
        room_id = self.kwargs['room_id']
        if user.role in ('admin', 'super_admin'):
            return get_object_or_404(SkillChatRoom, pk=room_id)
        return get_object_or_404(
            SkillChatRoom,
            Q(pk=room_id),
            Q(hirer=user) | Q(skill_user=user)
        )

    def get_queryset(self):
        room = self._get_room()
        # Support polling: ?after=<message_id> to get only new messages
        after_id = self.request.query_params.get('after')
        qs = ChatMessage.objects.filter(room=room).select_related('sender')
        if after_id:
            qs = qs.filter(id__gt=after_id)
        return qs

    def create(self, request, *args, **kwargs):
        room = self._get_room()
        user = request.user

        # Leaders and admin are read-only
        if user.is_leader and user != room.hirer and user != room.skill_user:
            return Response({'detail': 'Read-only access.'}, status=403)
        if user.role in ('admin', 'super_admin'):
            return Response({'detail': 'Read-only access.'}, status=403)

        # Must be hirer or skill_user
        if user not in (room.hirer, room.skill_user):
            return Response({'detail': 'Permission denied.'}, status=403)

        text = request.data.get('text', '').strip()
        file = request.FILES.get('file')

        if not text and not file:
            return Response({'detail': 'Message text or file is required.'}, status=400)

        # File size validation (5MB)
        if file and file.size > 5 * 1024 * 1024:
            return Response({'detail': 'File size must be under 5MB.'}, status=400)

        # File type validation
        if file:
            allowed = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.pdf']
            import os
            ext = os.path.splitext(file.name)[1].lower()
            if ext not in allowed:
                return Response({'detail': 'Only images and PDF files are allowed.'}, status=400)

        msg = ChatMessage.objects.create(
            room=room, sender=user, text=text, file=file or None
        )

        # Notify the other party
        other = room.skill_user if user == room.hirer else room.hirer
        notify(other, f'New message from {user.full_name}', text or '[file]')

        # Update room timestamp
        room.save(update_fields=['updated_at'])

        return Response(
            ChatMessageSerializer(msg, context={'request': request}).data,
            status=status.HTTP_201_CREATED
        )


class MarkWorkCompletedView(views.APIView):
    """POST /api/chat/rooms/<pk>/complete/ — skill_user marks work as done."""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        room = get_object_or_404(SkillChatRoom, pk=pk, skill_user=request.user)
        if room.status not in (SkillChatRoom.STATUS_OPEN, SkillChatRoom.STATUS_ASSIGNED):
            return Response({'detail': 'Work is already completed or reviewed.'}, status=400)
        room.status = SkillChatRoom.STATUS_COMPLETED
        room.save(update_fields=['status', 'updated_at'])
        notify(
            room.hirer,
            'Work marked as completed',
            f'{request.user.full_name} has marked the work as completed. Please leave a review.',
        )
        return Response({'detail': 'Work marked as completed.'})


class LeaveReviewView(views.APIView):
    """POST /api/chat/rooms/<pk>/review/ — hirer leaves review after completion."""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        room = get_object_or_404(SkillChatRoom, pk=pk, hirer=request.user)

        if room.status != SkillChatRoom.STATUS_COMPLETED:
            return Response({'detail': 'Work must be marked as completed first.'}, status=400)

        if hasattr(room, 'review'):
            return Response({'detail': 'You have already reviewed this work.'}, status=400)

        serializer = WorkReviewSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        review = serializer.save(
            room=room,
            reviewer=request.user,
            reviewed_user=room.skill_user,
        )

        room.status = SkillChatRoom.STATUS_REVIEWED
        room.save(update_fields=['status', 'updated_at'])

        notify(
            room.skill_user,
            f'{request.user.full_name} left you a review',
            f'Rating: {review.rating}★ — {review.comment or "No comment"}',
        )

        return Response(WorkReviewSerializer(review).data, status=status.HTTP_201_CREATED)


class UserReviewsView(generics.ListAPIView):
    """GET /api/chat/users/<user_id>/reviews/ — public: all reviews for a skill user."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = WorkReviewSerializer

    def get_queryset(self):
        return WorkReview.objects.filter(
            reviewed_user_id=self.kwargs['user_id']
        ).select_related('reviewer', 'reviewed_user')

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        agg = qs.aggregate(avg_rating=Avg('rating'))
        data = self.get_serializer(qs, many=True).data
        return Response({
            'avg_rating': round(agg['avg_rating'] or 0, 1),
            'total_reviews': qs.count(),
            'reviews': data,
        })