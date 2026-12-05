from rest_framework import generics, views, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction
from django.utils import timezone

from .models import (
    LeaderLevel, LeaderLevelPermission, LeaderProfile,
    PromotionRequest, MemberTransferLog, TicketProgressUpdate
)
from .serializers import (
    LeaderLevelSerializer, LeaderLevelLiteSerializer,
    LeaderLevelPermissionSerializer, LeaderProfileSerializer,
    PromotionRequestSerializer, TicketProgressUpdateSerializer,
    ApprovalChainSerializer,
)
from accounts.permissions import IsAdmin
from notifications.models import Notification
from notifications.utils import safe_notify


def notify(recipient, n_type, title, message, ticket=None):
    safe_notify(
        recipient=recipient, notification_type=n_type,
        title=title, message=message, ticket=ticket
    )


# ── Leader Level CRUD (Admin only) ─────────────────────────────────────────

class LeaderLevelListCreateView(generics.ListCreateAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    queryset = LeaderLevel.objects.prefetch_related('permissions').order_by('level_order')

    def get_serializer_class(self):
        if self.request.query_params.get('lite'):
            return LeaderLevelLiteSerializer
        return LeaderLevelSerializer


class LeaderLevelDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class = LeaderLevelSerializer
    queryset = LeaderLevel.objects.prefetch_related('permissions')


class LeaderLevelPermissionUpdateView(views.APIView):
    """
    POST /api/hierarchy/levels/<level_id>/permissions/
    Bulk update all permissions for a leader level at once (like the screenshot).
    """
    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, level_id):
        try:
            level = LeaderLevel.objects.get(pk=level_id)
        except LeaderLevel.DoesNotExist:
            return Response({'detail': 'Level not found.'}, status=404)

        permissions_data = request.data.get('permissions', [])
        with transaction.atomic():
            for perm_data in permissions_data:
                module = perm_data.get('module')
                if not module:
                    continue
                perm, _ = LeaderLevelPermission.objects.get_or_create(
                    leader_level=level, module=module
                )
                perm.can_view = perm_data.get('can_view', perm.can_view)
                perm.can_create = perm_data.get('can_create', perm.can_create)
                perm.can_edit = perm_data.get('can_edit', perm.can_edit)
                perm.can_delete = perm_data.get('can_delete', perm.can_delete)
                perm.can_reject = perm_data.get('can_reject', perm.can_reject)
                perm.can_approve = perm_data.get('can_approve', perm.can_approve)
                perm.save()

        serializer = LeaderLevelSerializer(level)
        return Response(serializer.data)


class ApprovalChainView(views.APIView):
    """GET /api/hierarchy/approval-chain/ — shows full chain for all levels."""
    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request):
        levels = LeaderLevel.objects.filter(is_active=True).order_by('level_order')
        result = []
        for level in levels:
            chain = []
            current = level.parent_level
            while current:
                chain.append({
                    'id': current.id,
                    'name': current.name,
                    'level_order': current.level_order,
                    'color': current.color
                })
                current = current.parent_level
            chain.append({'id': None, 'name': 'Admin', 'level_order': 999, 'color': '#16a34a'})
            result.append({
                'level_id': level.id,
                'level_name': level.name,
                'level_order': level.level_order,
                'color': level.color,
                'approver_chain': chain
            })
        return Response(result)


# ── Leader Profiles ────────────────────────────────────────────────────────

class LeaderProfileListView(generics.ListAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class = LeaderProfileSerializer

    def get_queryset(self):
        qs = LeaderProfile.objects.select_related(
            'user', 'leader_level', 'parent_leader__user'
        )
        level_id = self.request.query_params.get('level')
        if level_id:
            qs = qs.filter(leader_level_id=level_id)
        return qs


class MyLeaderProfileView(views.APIView):
    """GET /api/hierarchy/my-profile/ — current leader's profile with stars."""
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = request.user
        try:
            profile = LeaderProfile.objects.select_related(
                'leader_level', 'parent_leader__user'
            ).get(user=user)
        except LeaderProfile.DoesNotExist:
            return Response(
                {'detail': 'No leader profile found.'},
                status=status.HTTP_404_NOT_FOUND
            )
        # Recalculate performance stars fresh
        profile.recalculate_performance_stars()
        serializer = LeaderProfileSerializer(profile)
        return Response(serializer.data)


# ── Promotion System ───────────────────────────────────────────────────────

class PromotionCheckView(views.APIView):
    """
    GET /api/hierarchy/promotion/check/
    Check if the current leader's group is due for promotion.
    Returns suggested nominee (highest star member).
    """
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from accounts.models import User
        user = request.user
        try:
            profile = LeaderProfile.objects.get(user=user)
        except LeaderProfile.DoesNotExist:
            return Response({'promotion_due': False})

        member_count = profile.get_member_count()
        threshold = profile.leader_level.member_threshold
        promotion_due = member_count >= threshold

        if not promotion_due:
            return Response({
                'promotion_due': False,
                'member_count': member_count,
                'threshold': threshold,
            })

        # Find highest-star direct member
        direct_members = User.objects.filter(
            referred_by=user, is_active=True, role='member'
        ).order_by('-star_count')

        suggested = direct_members.first()

        return Response({
            'promotion_due': True,
            'member_count': member_count,
            'threshold': threshold,
            'suggested_nominee': {
                'id': suggested.id,
                'full_name': suggested.full_name,
                'star_count': suggested.star_count,
            } if suggested else None,
            'all_members': [
                {
                    'id': m.id,
                    'full_name': m.full_name,
                    'star_count': m.star_count,
                    'date_joined': m.date_joined.isoformat()
                }
                for m in direct_members
            ],
        })


class PromotionRequestCreateView(views.APIView):
    """
    POST /api/hierarchy/promotion/request/
    Leader submits a promotion request for a nominee.
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        from accounts.models import User
        user = request.user

        try:
            profile = LeaderProfile.objects.select_related(
                'leader_level__parent_level', 'parent_leader__user'
            ).get(user=user)
        except LeaderProfile.DoesNotExist:
            return Response(
                {'detail': 'No leader profile found.'},
                status=status.HTTP_403_FORBIDDEN
            )

        nominee_id = request.data.get('nominee_id')
        member_ids_to_transfer = request.data.get('members_to_transfer', [])

        try:
            nominee = User.objects.get(pk=nominee_id, referred_by=user)
        except User.DoesNotExist:
            return Response(
                {'detail': 'Nominee must be a direct member under you.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # The nominee gets promoted to the SAME level as the requesting leader
        target_level = profile.leader_level

        # Find the approver = parent leader
        if profile.parent_leader:
            approver = profile.parent_leader.user
        else:
            # No parent leader → goes to admin
            approver = User.objects.filter(
                role__in=['admin', 'super_admin'], is_active=True
            ).first()

        # Find suggested nominee (highest star member)
        suggested = User.objects.filter(
            referred_by=user, is_active=True, role='member'
        ).order_by('-star_count').first()

        with transaction.atomic():
            promo = PromotionRequest.objects.create(
                requesting_leader=user,
                nominee=nominee,
                target_level=target_level,
                approver=approver,
                suggested_nominee=suggested,
            )
            # Add selected members to transfer
            transfer_members = User.objects.filter(
                id__in=member_ids_to_transfer,
                referred_by=user,
                is_active=True
            )
            promo.members_to_transfer.set(transfer_members)

        # Notify approver
        if approver:
            notify(
                approver,
                Notification.TYPE_REFERRAL_REQUEST,
                'Promotion approval needed',
                f'{user.full_name} wants to promote {nominee.full_name} '
                f'as a new {target_level.name}.',
            )

        # Notify admin
        from accounts.models import User as UserModel
        for admin in UserModel.objects.filter(
            role__in=['admin', 'super_admin'], is_active=True
        ):
            notify(
                admin,
                Notification.TYPE_REFERRAL_REQUEST,
                'Promotion request submitted',
                f'{user.full_name} submitted a promotion request for {nominee.full_name}.',
            )

        serializer = PromotionRequestSerializer(promo)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class PromotionRequestListView(generics.ListAPIView):
    """List promotion requests — admin sees all, leaders see requests needing their approval."""
    permission_classes = (IsAuthenticated,)
    serializer_class = PromotionRequestSerializer

    def get_queryset(self):
        user = self.request.user
        qs = PromotionRequest.objects.select_related(
            'requesting_leader', 'nominee', 'target_level',
            'approver', 'suggested_nominee'
        ).prefetch_related('members_to_transfer')

        if user.role in ('admin', 'super_admin'):
            return qs
        # Leader sees requests assigned to them for approval
        return qs.filter(approver=user, status=PromotionRequest.STATUS_PENDING)


class PromotionApproveView(views.APIView):
    """POST /api/hierarchy/promotion/<pk>/approve/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        from accounts.models import User
        try:
            promo = PromotionRequest.objects.select_related(
                'requesting_leader', 'nominee', 'target_level'
            ).prefetch_related('members_to_transfer').get(pk=pk)
        except PromotionRequest.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if promo.approver != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)

        if promo.status != PromotionRequest.STATUS_PENDING:
            return Response({'detail': 'Already processed.'}, status=400)

        with transaction.atomic():
            # 1. Promote nominee to leader role
            nominee = promo.nominee
            nominee.role = 'leader'
            nominee.save(update_fields=['role'])

            # 2. Generate referral code + token for new leader
            if nominee.area:
                from referrals.utils import generate_referral_code
                from referrals.token_utils import generate_referral_token
                try:
                    referral_code, referral_token = generate_referral_code('leader', nominee.area)
                    nominee.referral_code = referral_code
                    nominee.referral_token = referral_token
                    nominee.save(update_fields=['referral_code', 'referral_token'])
                except Exception:
                    pass

            # 3. Create LeaderProfile for new leader
            requesting_profile = LeaderProfile.objects.filter(
                user=promo.requesting_leader
            ).first()

            new_leader_profile = LeaderProfile.objects.create(
                user=nominee,
                leader_level=promo.target_level,
                parent_leader=requesting_profile.parent_leader if requesting_profile else None,
                promoted_at=timezone.now(),
            )

            # 4. Transfer selected members to new leader
            for member in promo.members_to_transfer.all():
                old_leader = member.referred_by
                # Update member's direct_leader reference (not referred_by — keep referral history)
                MemberTransferLog.objects.create(
                    promotion_request=promo,
                    member=member,
                    from_leader=promo.requesting_leader,
                    to_leader=nominee,
                )

            # 5. Finalise
            promo.status = PromotionRequest.STATUS_APPROVED
            promo.responded_at = timezone.now()
            promo.save(update_fields=['status', 'responded_at'])

        # Notify nominee
        notify(
            nominee,
            Notification.TYPE_REFERRAL_REQUEST,
            '🎉 Congratulations! You are now a leader',
            f'You have been promoted to {promo.target_level.name}. '
            f'Your referral code: {nominee.referral_code}',
        )

        # Notify requesting leader
        notify(
            promo.requesting_leader,
            Notification.TYPE_REFERRAL_REQUEST,
            'Promotion approved',
            f'{nominee.full_name} has been approved as a new {promo.target_level.name}.',
        )

        return Response({'detail': 'Promotion approved successfully.'})


class PromotionRejectView(views.APIView):
    """POST /api/hierarchy/promotion/<pk>/reject/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        try:
            promo = PromotionRequest.objects.get(pk=pk)
        except PromotionRequest.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if promo.approver != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)

        reason = request.data.get('rejection_reason', '').strip()
        if not reason:
            return Response({'detail': 'Rejection reason required.'}, status=400)

        promo.status = PromotionRequest.STATUS_REJECTED
        promo.rejection_reason = reason
        promo.responded_at = timezone.now()
        promo.save(update_fields=['status', 'rejection_reason', 'responded_at'])

        notify(
            promo.requesting_leader,
            Notification.TYPE_REFERRAL_REQUEST,
            'Promotion request rejected',
            f'Your promotion request for {promo.nominee.full_name} was rejected. '
            f'Reason: {reason}',
        )

        return Response({'detail': 'Promotion request rejected.'})


# ── Ticket Progress Updates ────────────────────────────────────────────────

class TicketProgressListCreateView(generics.ListCreateAPIView):
    """
    GET/POST /api/hierarchy/tickets/<ticket_id>/progress/
    Anyone involved in a ticket can post progress updates.
    """
    permission_classes = (IsAuthenticated,)
    serializer_class = TicketProgressUpdateSerializer

    def get_queryset(self):
        return TicketProgressUpdate.objects.filter(
            ticket_id=self.kwargs['ticket_id']
        ).select_related('author')

    def perform_create(self, serializer):
        from tickets.models import Ticket
        ticket = Ticket.objects.get(pk=self.kwargs['ticket_id'])
        serializer.save(author=self.request.user, ticket=ticket)

        # Notify all parties
        parties = set()
        if ticket.raised_by_id:
            parties.add(ticket.raised_by_id)
        if ticket.assigned_member_id:
            parties.add(ticket.assigned_member_id)
        if ticket.leader_id:
            parties.add(ticket.leader_id)
        parties.discard(self.request.user.id)

        from accounts.models import User
        for uid in parties:
            try:
                recipient = User.objects.get(pk=uid)
                notify(
                    recipient,
                    Notification.TYPE_TICKET_PUBLISHED,
                    'Ticket progress update',
                    f'{self.request.user.full_name} posted an update on "{ticket.title}".',
                    ticket
                )
            except User.DoesNotExist:
                pass


# ── Leader Level Permissions for current user ──────────────────────────────

class MyLevelPermissionsView(views.APIView):
    """GET /api/hierarchy/my-permissions/ — returns permissions for logged-in leader."""
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        try:
            profile = LeaderProfile.objects.select_related(
                'leader_level'
            ).get(user=request.user)
        except LeaderProfile.DoesNotExist:
            return Response({'permissions': []})

        perms = LeaderLevelPermission.objects.filter(
            leader_level=profile.leader_level
        )
        serializer = LeaderLevelPermissionSerializer(perms, many=True)
        return Response({
            'leader_level': profile.leader_level.name,
            'level_order': profile.leader_level.level_order,
            'color': profile.leader_level.color,
            'permissions': serializer.data,
        })