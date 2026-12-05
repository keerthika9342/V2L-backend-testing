from rest_framework import generics, status, views
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from django.utils import timezone
from django.db import transaction, models
from django.http import Http404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter

from .models import Ticket, TicketMemberRequest, TicketExtensionRequest, TicketWithdrawalRequest
from .serializers import (
    TicketListSerializer, TicketDetailSerializer, TicketCreateSerializer,
    TicketRejectSerializer, TicketRateSerializer, TicketResolutionSerializer,
    TicketMemberRequestSerializer, TicketExtensionRequestSerializer,
    TicketWithdrawalRequestSerializer, WithdrawalResponseSerializer,
    ExtensionResponseSerializer,
)
from accounts.permissions import IsAdmin, IsLeader, IsMember, IsBeneficiary, IsAdminOrLeader
from notifications.models import Notification
from notifications.utils import safe_notify


def notify(recipient, n_type, title, message, ticket=None):
    safe_notify(
        recipient=recipient, notification_type=n_type,
        title=title, message=message, ticket=ticket
    )


def get_sub_user_ids(user):
    """
    Get all user IDs below this user in the hierarchy.
    FIX: uses a single DB query to load all relationships,
    then walks the tree in Python — eliminates N+1 queries.
    """
    from accounts.models import User

    # Single query: fetch all active (id, referred_by_id) pairs
    all_pairs = User.objects.filter(
        is_active=True
    ).values_list('id', 'referred_by_id')

    # Build adjacency map in Python (no more per-user DB queries)
    children_map: dict = {}
    for uid, parent_id in all_pairs:
        if parent_id not in children_map:
            children_map[parent_id] = []
        children_map[parent_id].append(uid)

    # BFS entirely in Python
    result = set()
    queue = [user.id]
    while queue:
        current_id = queue.pop()
        for child_id in children_map.get(current_id, []):
            if child_id not in result:
                result.add(child_id)
                queue.append(child_id)
    return result


class TicketListView(generics.ListAPIView):
    """
    Returns tickets visible to the current user based on role + hierarchy.
    - Admin/SuperAdmin: all tickets
    - Leader: tickets raised by anyone below them in hierarchy (all levels)
    - Member: tickets in their area (excluding pending_leader) + own tickets
    - Beneficiary: only their own tickets
    Supports ?raised_by=<id> for My Tickets tab.
    """
    permission_classes = (IsAuthenticated,)
    serializer_class = TicketListSerializer
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ('status', 'raiser_role', 'raised_for', 'service', 'area')
    search_fields = ('title', 'description')
    ordering_fields = ('created_at', 'sla_deadline')
    ordering = ('-created_at',)

    def get_queryset(self):
        user = self.request.user
        qs = Ticket.objects.select_related(
            'raised_by', 'assigned_member', 'leader', 'service__department', 'area'
        )

        # General tickets are open to anyone in the same area to see and claim
        # — this OR-clause is layered onto each role's normal visibility below,
        # rather than replacing it, so Self-ticket visibility stays unchanged.
        general_in_area = (
            models.Q(raised_for=Ticket.SCOPE_GENERAL, area=user.area)
            & ~models.Q(status=Ticket.STATUS_PENDING_LEADER)
        ) if user.area else models.Q(pk__in=[])

        if user.role in ('admin', 'super_admin'):
            base_qs = qs

        elif user.role == 'leader':
            # Leader sees tickets from everyone below them in hierarchy,
            # plus any General ticket raised in their own area by anyone.
            sub_ids = get_sub_user_ids(user)
            sub_ids.add(user.id)  # include own tickets
            base_qs = qs.filter(models.Q(raised_by_id__in=sub_ids) | general_in_area)

        elif user.role == 'member':
            # Members see area tickets (published) + own tickets
            base_qs = qs.filter(area=user.area).exclude(
                status=Ticket.STATUS_PENDING_LEADER
            )

        elif user.role == 'beneficiary':
            # Beneficiaries see their own tickets, plus any General ticket
            # in their area (so they can claim/help solve it too).
            base_qs = qs.filter(models.Q(raised_by=user) | general_in_area)

        else:
            return qs.none()

        # Optional ?raised_by= filter for "My Tickets" tab
        raised_by_id = self.request.query_params.get('raised_by')
        if raised_by_id:
            try:
                base_qs = base_qs.filter(raised_by_id=int(raised_by_id))
            except (ValueError, TypeError):
                pass

        return base_qs


class TicketDetailView(generics.RetrieveAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = TicketDetailSerializer

    def get_queryset(self):
        user = self.request.user
        qs = Ticket.objects.select_related(
            'raised_by', 'assigned_member', 'leader', 'service__department', 'area'
        ).prefetch_related('member_requests__member', 'progress_updates__author')

        if user.role in ('admin', 'super_admin'):
            return qs
        if user.role == 'leader':
            sub_ids = get_sub_user_ids(user)
            sub_ids.add(user.id)
            return qs.filter(raised_by_id__in=sub_ids)
        if user.role == 'member':
            return qs.filter(area=user.area).exclude(status=Ticket.STATUS_PENDING_LEADER)
        if user.role == 'beneficiary':
            return qs.filter(raised_by=user)
        return qs.none()


class TicketCreateView(views.APIView):
    """
    POST /api/tickets/create/
    All roles can raise tickets.
    Tickets auto-publish immediately (no approval step).
    """
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def post(self, request):
        user = request.user
        if not user.area:
            return Response(
                {'detail': 'You are not assigned to an area.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from accounts.models import User as UserModel

        # ── FIX: load entire referred_by chain in ONE query ───────────────
        # Old code: current = user.referred_by; while current: current = current.referred_by
        # Each .referred_by access fired a lazy DB query → N queries → hang
        # New: load all users with their referred_by_id in one query, walk in Python

        all_users = {
            u['id']: u
            for u in UserModel.objects.filter(is_active=True).values(
                'id', 'role', 'referred_by_id'
            )
        }

        # Find nearest leader above user by walking the map in Python (no DB queries)
        leader_id = None
        current_id = all_users.get(user.id, {}).get('referred_by_id')
        visited = set()
        while current_id and current_id not in visited:
            visited.add(current_id)
            u = all_users.get(current_id)
            if not u:
                break
            if u['role'] == 'leader':
                leader_id = current_id
                break
            current_id = u.get('referred_by_id')

        leader = UserModel.objects.get(pk=leader_id) if leader_id else None

        # Build clean data dict — area from user, not from form
        post_data = {
            'title': request.data.get('title', ''),
            'description': request.data.get('description', ''),
            'service': request.data.get('service', ''),
            'area': str(user.area.id),
            'raised_for': request.data.get('raised_for', Ticket.SCOPE_SELF),
        }
        proof_file = request.FILES.get('proof')
        if proof_file:
            post_data['proof'] = proof_file

        serializer = TicketCreateSerializer(data=post_data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            ticket = serializer.save(
                raised_by=user,
                raiser_role=user.role,
                area=user.area,
                leader=leader,
            )
            # Auto-publish immediately
            ticket.publish()

            # ── Collect all users to notify ───────────────────────────────
            # Walk down from leader to collect sub-users (already in all_users map)
            notify_ids = get_sub_user_ids(leader) if leader else set()
            if leader_id:
                notify_ids.add(leader_id)
            notify_ids.discard(user.id)

            # Collect leaders above (walk up in Python using the map)
            above_leader_ids = set()
            if leader_id:
                current_id = all_users.get(leader_id, {}).get('referred_by_id')
                visited2 = set()
                while current_id and current_id not in visited2:
                    visited2.add(current_id)
                    u = all_users.get(current_id)
                    if not u:
                        break
                    if u['role'] == 'leader':
                        above_leader_ids.add(current_id)
                    current_id = u.get('referred_by_id')

            all_notify_ids = notify_ids | above_leader_ids

            # Single bulk INSERT for all notifications
            if all_notify_ids:
                recipients = UserModel.objects.filter(
                    pk__in=all_notify_ids, is_active=True
                )
                try:
                    Notification.objects.bulk_create([
                        Notification(
                            recipient=recipient,
                            notification_type=Notification.TYPE_TICKET_PUBLISHED,
                            title='New ticket available' if recipient.id in notify_ids else 'New ticket in your area',
                            message=f'{user.full_name} raised: "{ticket.title}".',
                            ticket=ticket,
                        )
                        for recipient in recipients
                    ], batch_size=500, ignore_conflicts=True)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception('Failed to bulk-create ticket-published notifications for ticket %s', ticket.id)

        return Response({
            'detail': 'Ticket published successfully.',
            'ticket_id': ticket.id
        }, status=status.HTTP_201_CREATED)


class TicketRejectView(views.APIView):
    """
    POST /api/tickets/<pk>/reject/
    Any leader in the hierarchy above the ticket raiser can reject.
    Admin can also reject.
    """
    permission_classes = (IsAuthenticated, IsAdminOrLeader)

    def post(self, request, pk):
        try:
            ticket = Ticket.objects.get(pk=pk)
        except Ticket.DoesNotExist:
            return Response({'detail': 'Ticket not found.'}, status=status.HTTP_404_NOT_FOUND)

        user = request.user

        # Check permission: admin always allowed, leader only if ticket is under them
        if user.role not in ('admin', 'super_admin'):
            sub_ids = get_sub_user_ids(user)
            sub_ids.add(user.id)
            if ticket.raised_by_id not in sub_ids:
                return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        # Check level permission
        if user.role == 'leader':
            try:
                from hierarchy.models import LeaderProfile, LeaderLevelPermission
                profile = LeaderProfile.objects.get(user=user)
                perm = LeaderLevelPermission.objects.filter(
                    leader_level=profile.leader_level, module='tickets'
                ).first()
                if perm and not perm.can_reject:
                    return Response(
                        {'detail': 'Your leader level does not have ticket rejection permission.'},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Exception:
                pass

        if ticket.status not in (
            Ticket.STATUS_PENDING_MEMBER, Ticket.STATUS_IN_PROGRESS
        ):
            return Response(
                {'detail': 'This ticket cannot be rejected at this stage.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TicketRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ticket.status = Ticket.STATUS_REJECTED
        ticket.rejection_reason = serializer.validated_data['rejection_reason']
        ticket.rejected_by = request.user
        ticket.save(update_fields=['status', 'rejection_reason', 'rejected_by'])

        notify(
            ticket.raised_by,
            Notification.TYPE_TICKET_PUBLISHED,
            'Your ticket was rejected',
            f'"{ticket.title}" was rejected. Reason: {ticket.rejection_reason}',
            ticket
        )

        return Response({'detail': 'Ticket rejected.'})


class MemberRequestTicketView(views.APIView):
    """POST /api/tickets/<pk>/request/ — Member expresses interest in resolving."""
    permission_classes = (IsAuthenticated, IsMember)

    def post(self, request, pk):
        try:
            ticket = Ticket.objects.get(
                pk=pk, area=request.user.area, status=Ticket.STATUS_PENDING_MEMBER
            )
        except Ticket.DoesNotExist:
            return Response({'detail': 'Ticket not available.'}, status=status.HTTP_404_NOT_FOUND)

        if ticket.raised_for == Ticket.SCOPE_GENERAL:
            return Response(
                {'detail': 'This is a general ticket — any member can claim it directly instead of requesting it.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if ticket.raised_by == request.user:
            return Response(
                {'detail': 'You cannot pick up a ticket you raised.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if TicketMemberRequest.objects.filter(ticket=ticket, member=request.user).exists():
            return Response(
                {'detail': 'You have already requested this ticket.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        TicketMemberRequest.objects.create(ticket=ticket, member=request.user)
        total_requests = TicketMemberRequest.objects.filter(
            ticket=ticket, status='pending'
        ).count()

        notify(
            ticket.raised_by,
            Notification.TYPE_MEMBER_REQUEST,
            'A member wants to resolve your ticket',
            f'{request.user.full_name} wants to resolve "{ticket.title}". '
            f'Total requests: {total_requests}.',
            ticket
        )

        return Response({'detail': 'Request submitted.', 'total_requests': total_requests})


class ClaimTicketView(views.APIView):
    """
    POST /api/tickets/<pk>/claim/ — General tickets only.
    Anyone in the ticket's area — leader, member, or another beneficiary —
    can claim it directly and start work immediately, except the person who
    raised it. No request/selection step, since it isn't a personal problem
    tied to one beneficiary — "anyone can solve it". Race-safe: if two
    people click at the same moment, only the first update actually lands
    (guarded by the status='pending_member' condition in the same UPDATE).
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        user = request.user
        try:
            ticket = Ticket.objects.get(pk=pk, area=user.area)
        except Ticket.DoesNotExist:
            return Response({'detail': 'Ticket not available.'}, status=status.HTTP_404_NOT_FOUND)

        if ticket.raised_for != Ticket.SCOPE_GENERAL:
            return Response(
                {'detail': 'This is a self ticket — the raiser needs to select a member, it cannot be claimed directly.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if ticket.raised_by == user:
            return Response(
                {'detail': 'You cannot claim a ticket you raised.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            # Conditional update: only succeeds if the ticket is still
            # unclaimed at this exact moment — this is what makes two
            # simultaneous claims safe (only one UPDATE actually matches a row).
            updated = Ticket.objects.filter(
                pk=ticket.pk, status=Ticket.STATUS_PENDING_MEMBER
            ).update(
                assigned_member=user,
                status=Ticket.STATUS_IN_PROGRESS,
                accepted_at=timezone.now(),
            )
            if not updated:
                return Response(
                    {'detail': 'Someone already claimed this ticket.'},
                    status=status.HTTP_409_CONFLICT,
                )
            ticket.refresh_from_db()
            from datetime import timedelta
            ticket.sla_deadline = ticket.accepted_at + timedelta(days=ticket.service.sla_days)
            ticket.save(update_fields=['sla_deadline'])

        notify(
            ticket.raised_by,
            Notification.TYPE_TICKET_ACCEPTED,
            'Your ticket has been claimed',
            f'{user.full_name} is now working on "{ticket.title}". '
            f'SLA deadline: {ticket.sla_deadline}.',
            ticket
        )

        return Response({'detail': 'Ticket claimed. Timer started.'})


class BeneficiarySelectMemberView(views.APIView):
    """POST /api/tickets/<pk>/select-member/ — Ticket owner picks a member."""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        user = request.user
        try:
            ticket = Ticket.objects.get(pk=pk)
        except Ticket.DoesNotExist:
            return Response({'detail': 'Ticket not found.'}, status=status.HTTP_404_NOT_FOUND)

        if user.id != ticket.raised_by_id and user != ticket.leader:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        if ticket.status != Ticket.STATUS_PENDING_MEMBER:
            return Response(
                {'detail': 'Ticket is not in a state for member selection.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if ticket.raised_for == Ticket.SCOPE_GENERAL:
            return Response(
                {'detail': 'This is a general ticket — it gets claimed directly by a member, not selected.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        member_request_id = request.data.get('member_request_id')
        try:
            member_req = TicketMemberRequest.objects.get(
                pk=member_request_id, ticket=ticket, status='pending'
            )
        except TicketMemberRequest.DoesNotExist:
            return Response({'detail': 'Member request not found.'}, status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            TicketMemberRequest.objects.filter(
                ticket=ticket, status='pending'
            ).exclude(pk=member_req.pk).update(status='rejected')
            member_req.status = 'accepted'
            member_req.save()
            ticket.assign_member(member_req.member)

        notify(
            member_req.member,
            Notification.TYPE_TICKET_ACCEPTED,
            'You have been selected!',
            f'You were selected to resolve "{ticket.title}". '
            f'SLA deadline: {ticket.sla_deadline}.',
            ticket
        )

        return Response({'detail': 'Member assigned. Timer started.'})


class SubmitResolutionView(views.APIView):
    """POST /api/tickets/<pk>/resolve/ — Whoever is currently assigned submits proof of resolution."""
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def post(self, request, pk):
        try:
            ticket = Ticket.objects.get(
                pk=pk, assigned_member=request.user, status=Ticket.STATUS_IN_PROGRESS
            )
        except Ticket.DoesNotExist:
            return Response(
                {'detail': 'Ticket not found or not assigned to you.'},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = TicketResolutionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ticket.status = Ticket.STATUS_PENDING_APPROVAL
        ticket.resolution_note = serializer.validated_data['resolution_note']
        if 'resolution_proof' in request.FILES:
            ticket.resolution_proof = request.FILES['resolution_proof']
        ticket.save(update_fields=['status', 'resolution_note', 'resolution_proof'])

        notify(
            ticket.raised_by,
            Notification.TYPE_RESOLUTION_SUBMITTED,
            'Resolution submitted for your ticket',
            f'{request.user.full_name} has submitted a resolution for '
            f'"{ticket.title}". Please review and approve.',
            ticket
        )

        return Response({'detail': 'Resolution submitted. Waiting for approval.'})


class ApproveResolutionView(views.APIView):
    """POST /api/tickets/<pk>/approve-resolution/ — Ticket owner approves and rates."""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        user = request.user
        try:
            ticket = Ticket.objects.get(pk=pk)
        except Ticket.DoesNotExist:
            return Response({'detail': 'Ticket not found.'}, status=status.HTTP_404_NOT_FOUND)

        if user.id != ticket.raised_by_id and user != ticket.leader:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        if ticket.status != Ticket.STATUS_PENDING_APPROVAL:
            return Response(
                {'detail': 'Ticket is not pending approval.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TicketRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            ticket.status = Ticket.STATUS_RESOLVED
            ticket.rating = serializer.validated_data['rating']
            ticket.rating_comment = serializer.validated_data.get('rating_comment', '')
            ticket.rated_at = timezone.now()
            ticket.resolved_at = timezone.now()
            ticket.save(update_fields=[
                'status', 'rating', 'rating_comment', 'rated_at', 'resolved_at'
            ])

            if ticket.assigned_member:
                ticket.assigned_member.add_star_rating(ticket.rating)

                # Update leader personal/performance stars up the hierarchy
                try:
                    from hierarchy.models import LeaderProfile
                    try:
                        lp = LeaderProfile.objects.get(user=ticket.assigned_member)
                        lp.personal_stars += ticket.rating
                        lp.personal_tickets_rated += 1
                        lp.save(update_fields=['personal_stars', 'personal_tickets_rated'])
                    except LeaderProfile.DoesNotExist:
                        pass

                    # Walk up chain using IDs only — no lazy loading
                    from accounts.models import User as _U
                    _all = {u['id']: u for u in _U.objects.values('id', 'role', 'referred_by_id')}
                    _cur_id = _all.get(ticket.assigned_member.id, {}).get('referred_by_id')
                    _seen = set()
                    while _cur_id and _cur_id not in _seen:
                        _seen.add(_cur_id)
                        _u = _all.get(_cur_id)
                        if not _u:
                            break
                        if _u['role'] == 'leader':
                            try:
                                lp = LeaderProfile.objects.get(user_id=_cur_id)
                                lp.recalculate_performance_stars()
                            except LeaderProfile.DoesNotExist:
                                pass
                        _cur_id = _u.get('referred_by_id')
                except Exception:
                    pass

        notify(
            ticket.assigned_member,
            Notification.TYPE_TICKET_RESOLVED,
            'Ticket resolved!',
            f'"{ticket.title}" was approved. You received a rating of {ticket.rating}.',
            ticket
        )

        return Response({'detail': 'Ticket marked as resolved. Thank you for your rating!'})


class ExtensionRequestView(views.APIView):
    """POST /api/tickets/<pk>/request-extension/"""
    permission_classes = (IsAuthenticated, IsMember)

    def post(self, request, pk):
        try:
            ticket = Ticket.objects.get(
                pk=pk, assigned_member=request.user, status=Ticket.STATUS_IN_PROGRESS
            )
        except Ticket.DoesNotExist:
            return Response(
                {'detail': 'Ticket not found or not in progress.'},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = TicketExtensionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        TicketExtensionRequest.objects.create(
            ticket=ticket,
            member=request.user,
            reason=serializer.validated_data['reason'],
            extra_days=serializer.validated_data.get('extra_days', 1),
        )

        notify(
            ticket.raised_by,
            Notification.TYPE_EXTENSION_REQUEST,
            'Extension requested',
            f'{request.user.full_name} has requested an extension for "{ticket.title}".',
            ticket
        )

        return Response({'detail': 'Extension request submitted.'})


class ExtensionResponseView(views.APIView):
    """POST /api/tickets/extension/<pk>/respond/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        try:
            ext_req = TicketExtensionRequest.objects.select_related('ticket').get(pk=pk)
        except TicketExtensionRequest.DoesNotExist:
            return Response({'detail': 'Extension request not found.'}, status=status.HTTP_404_NOT_FOUND)

        ticket = ext_req.ticket
        if request.user.id != ticket.raised_by_id and request.user != ticket.leader:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = ExtensionResponseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ext_req.status = serializer.validated_data['status']
        ext_req.responded_at = timezone.now()
        ext_req.save()

        if ext_req.status == 'approved':
            from datetime import timedelta
            extra = serializer.validated_data.get('extra_days', ext_req.extra_days)
            ticket.sla_deadline += timedelta(days=extra)
            ticket.save(update_fields=['sla_deadline'])
            notify(
                ext_req.member,
                Notification.TYPE_EXTENSION_REQUEST,
                'Extension approved',
                f'Your extension for "{ticket.title}" was approved. '
                f'New deadline: {ticket.sla_deadline}.',
                ticket
            )
        else:
            notify(
                ext_req.member,
                Notification.TYPE_EXTENSION_REQUEST,
                'Extension rejected',
                f'Your extension request for "{ticket.title}" was rejected.',
                ticket
            )

        return Response({'detail': f'Extension request {ext_req.status}.'})


class WithdrawGeneralTicketView(views.APIView):
    """
    POST /api/tickets/<pk>/withdraw-general/ — General tickets only.
    The member/leader/beneficiary currently working on it can step back
    immediately if they can't finish it — no leader approval needed (unlike
    the Self-ticket withdrawal flow), since the ticket just re-enters the
    open pool for anyone else to claim.
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        user = request.user
        try:
            ticket = Ticket.objects.get(
                pk=pk, assigned_member=user, status=Ticket.STATUS_IN_PROGRESS
            )
        except Ticket.DoesNotExist:
            return Response(
                {'detail': 'Ticket not found or not assigned to you.'},
                status=status.HTTP_404_NOT_FOUND
            )

        if ticket.raised_for != Ticket.SCOPE_GENERAL:
            return Response(
                {'detail': 'This is a self ticket — use the withdrawal request flow instead, which needs leader approval.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            ticket.assigned_member = None
            ticket.status = Ticket.STATUS_PENDING_MEMBER
            ticket.accepted_at = None
            ticket.sla_deadline = None
            ticket.save(update_fields=['assigned_member', 'status', 'accepted_at', 'sla_deadline'])

        notify(
            ticket.raised_by,
            Notification.TYPE_WITHDRAWAL_REQUEST,
            'Ticket back in the open pool',
            f'{user.full_name} was unable to complete "{ticket.title}". '
            f'It is open for anyone to claim again.',
            ticket
        )

        return Response({'detail': 'Withdrawn. Ticket is open for anyone to claim again.'})


class WithdrawalRequestView(views.APIView):
    """POST /api/tickets/<pk>/withdraw/"""
    permission_classes = (IsAuthenticated, IsMember)

    def post(self, request, pk):
        try:
            ticket = Ticket.objects.get(
                pk=pk, assigned_member=request.user, status=Ticket.STATUS_IN_PROGRESS
            )
        except Ticket.DoesNotExist:
            return Response(
                {'detail': 'Ticket not found or not in progress.'},
                status=status.HTTP_404_NOT_FOUND
            )

        if TicketWithdrawalRequest.objects.filter(
            ticket=ticket, member=request.user, status='pending'
        ).exists():
            return Response(
                {'detail': 'A withdrawal request is already pending.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TicketWithdrawalRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        TicketWithdrawalRequest.objects.create(
            ticket=ticket,
            member=request.user,
            reason=serializer.validated_data['reason'],
        )

        if ticket.leader:
            notify(
                ticket.leader,
                Notification.TYPE_WITHDRAWAL_REQUEST,
                'Withdrawal requested',
                f'{request.user.full_name} wants to withdraw from "{ticket.title}".',
                ticket
            )

        return Response({'detail': 'Withdrawal request submitted.'})


class WithdrawalResponseView(views.APIView):
    """POST /api/tickets/withdrawal/<pk>/respond/"""
    permission_classes = (IsAuthenticated, IsLeader)

    def post(self, request, pk):
        try:
            w_req = TicketWithdrawalRequest.objects.select_related(
                'ticket', 'member'
            ).get(pk=pk)
        except TicketWithdrawalRequest.DoesNotExist:
            return Response({'detail': 'Withdrawal request not found.'}, status=status.HTTP_404_NOT_FOUND)

        ticket = w_req.ticket
        if request.user != ticket.leader:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = WithdrawalResponseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            w_req.status = serializer.validated_data['status']
            w_req.leader_response_reason = serializer.validated_data['leader_response_reason']
            w_req.responded_at = timezone.now()
            w_req.save()

            if w_req.status in ('allowed_no_penalty', 'allowed_with_penalty'):
                if w_req.status == 'allowed_with_penalty':
                    w_req.member.add_star_rating(-3)

                ticket.assigned_member = None
                ticket.status = Ticket.STATUS_PENDING_MEMBER
                ticket.accepted_at = None
                ticket.sla_deadline = None
                ticket.save(update_fields=[
                    'assigned_member', 'status', 'accepted_at', 'sla_deadline'
                ])

                notify(
                    w_req.member,
                    Notification.TYPE_WITHDRAWAL_REQUEST,
                    'Withdrawal approved',
                    f'Your withdrawal from "{ticket.title}" was approved.',
                    ticket
                )
            else:
                notify(
                    w_req.member,
                    Notification.TYPE_WITHDRAWAL_REQUEST,
                    'Withdrawal rejected',
                    f'Your withdrawal from "{ticket.title}" was rejected. '
                    f'Reason: {w_req.leader_response_reason}',
                    ticket
                )

        return Response({'detail': f'Withdrawal {w_req.status}.'})


class TicketMemberRequestsListView(generics.ListAPIView):
    """GET /api/tickets/<pk>/member-requests/"""
    permission_classes = (IsAuthenticated,)
    serializer_class = TicketMemberRequestSerializer

    def get_queryset(self):
        user = self.request.user
        visible_tickets = Ticket.objects.filter(pk=self.kwargs['pk'])

        if user.role in ('admin', 'super_admin'):
            pass
        elif user.role == 'leader':
            visible_ids = get_sub_user_ids(user)
            visible_ids.add(user.id)
            visible_tickets = visible_tickets.filter(raised_by_id__in=visible_ids)
        elif user.role == 'member':
            visible_tickets = visible_tickets.filter(
                area=user.area
            ).exclude(status=Ticket.STATUS_PENDING_LEADER)
        elif user.role == 'beneficiary':
            visible_tickets = visible_tickets.filter(raised_by=user)
        else:
            visible_tickets = visible_tickets.none()

        ticket = visible_tickets.first()
        if ticket is None:
            raise Http404

        return TicketMemberRequest.objects.filter(
            ticket=ticket
        ).select_related('member')