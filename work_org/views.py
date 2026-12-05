from rest_framework import generics, views, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction
from django.utils import timezone
from django.db.models import Q as models_Q
from .models import (
    SkillCategory, UserSkill, OrgCategory,
    Organisation, OrgApprovalLog, OrgPost, JobApplication
)
from .serializers import (
    SkillCategorySerializer, UserSkillSerializer,
    OrgCategorySerializer, OrganisationSerializer,
    OrganisationCreateSerializer, OrgPostSerializer,
    JobApplicationSerializer,
)
from accounts.permissions import IsAdmin
from notifications.models import Notification
from notifications.utils import safe_notify


def notify(recipient, n_type, title, message):
    safe_notify(
        recipient=recipient,
        notification_type=n_type,
        title=title,
        message=message,
    )


def _get_first_approver(owner):
    """
    Walk up the leader hierarchy from the org owner's area to find
    the first available leader to approve — mirrors the promotion chain.
    The owner's area → street-level leader → their parent → ... → admin.
    """
    from accounts.models import User
    from hierarchy.models import LeaderProfile

    area = owner.area
    if not area:
        # No area — fall straight to admin
        return User.objects.filter(role__in=['admin', 'super_admin'], is_active=True).first()

    # Find the lowest-level active leader in the same area
    lowest_leader_profile = (
        LeaderProfile.objects
        .filter(user__area=area, is_active=True)
        .select_related('leader_level', 'user')
        .order_by('leader_level__level_order')
        .first()
    )

    if lowest_leader_profile:
        return lowest_leader_profile.user

    # No leader in this area — go to admin
    return User.objects.filter(role__in=['admin', 'super_admin'], is_active=True).first()


def _get_next_approver(current_approver):
    """
    Given the current approver, return the next approver up the chain.
    Returns None when the chain is exhausted (admin already approved).
    """
    from accounts.models import User
    from hierarchy.models import LeaderProfile

    if current_approver.role in ('admin', 'super_admin'):
        return None

    try:
        profile = LeaderProfile.objects.select_related(
            'parent_leader__user'
        ).get(user=current_approver)
        if profile.parent_leader:
            return profile.parent_leader.user
        # No parent leader → goes to admin
        return User.objects.filter(role__in=['admin', 'super_admin'], is_active=True).first()
    except LeaderProfile.DoesNotExist:
        return User.objects.filter(role__in=['admin', 'super_admin'], is_active=True).first()


# ── Skill Categories (admin CRUD, public read) ─────────────────────────────

class SkillCategoryListCreateView(generics.ListCreateAPIView):
    serializer_class = SkillCategorySerializer
    queryset = SkillCategory.objects.filter(is_active=True).order_by('name')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsAdmin()]


class SkillCategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class   = SkillCategorySerializer
    queryset           = SkillCategory.objects.all()


# ── User Skills ────────────────────────────────────────────────────────────

class MySkillsView(generics.ListCreateAPIView):
    """GET/POST /api/work/my-skills/ — current user adds/views their own skills."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = UserSkillSerializer

    def get_queryset(self):
        return UserSkill.objects.filter(user=self.request.user).select_related('skill')

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class MySkillDeleteView(generics.DestroyAPIView):
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        return UserSkill.objects.filter(user=self.request.user)


class SkillSearchView(generics.ListAPIView):
    """
    GET /api/work/skills/search/?skill=<id>&area=<id>&pin_code=<xxx>
    Anyone can search for people with a given skill, optionally filtered by area or pin_code.
    """
    permission_classes = (IsAuthenticated,)
    serializer_class   = UserSkillSerializer

    def get_queryset(self):
        qs = UserSkill.objects.select_related('user__area', 'skill').filter(
            user__is_active=True
        ).exclude(user=self.request.user)
        skill_id = self.request.query_params.get('skill')
        area_id  = self.request.query_params.get('area')
        pin_code = self.request.query_params.get('pin_code')

        if skill_id:
            qs = qs.filter(skill_id=skill_id)
        if area_id:
            qs = qs.filter(user__area_id=area_id)
        if pin_code:
            qs = qs.filter(user__area__pin_code=pin_code)
        return qs


# ── Org Categories (admin CRUD, public read) ───────────────────────────────

class OrgCategoryListCreateView(generics.ListCreateAPIView):
    serializer_class = OrgCategorySerializer
    queryset = OrgCategory.objects.filter(is_active=True).order_by('name')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsAdmin()]


class OrgCategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class   = OrgCategorySerializer
    queryset           = OrgCategory.objects.all()


# ── Organisations ──────────────────────────────────────────────────────────

class OrganisationListCreateView(generics.ListCreateAPIView):
    """
    GET  /api/work/organisations/      — list approved orgs (all users)
    POST /api/work/organisations/      — create org (non-beneficiary only)
    """
    permission_classes = (IsAuthenticated,)

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return OrganisationCreateSerializer
        return OrganisationSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role in ('admin', 'super_admin'):
            return Organisation.objects.select_related(
                'owner', 'category', 'area', 'current_approver'
            ).prefetch_related('approval_logs__actor')
        # Public sees only approved orgs
        return Organisation.objects.filter(status='approved', is_active=True).select_related(
            'owner', 'category', 'area'
        )

    def create(self, request, *args, **kwargs):
        if request.user.role == 'beneficiary':
            return Response(
                {'detail': 'Beneficiaries cannot create organisations.'},
                status=status.HTTP_403_FORBIDDEN
            )
        serializer = OrganisationCreateSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        # Auto-set area from owner's area if not provided
        area = serializer.validated_data.get('area') or request.user.area

        with transaction.atomic():
            org = serializer.save(owner=request.user, area=area)
            first_approver = _get_first_approver(request.user)
            org.current_approver = first_approver
            org.save(update_fields=['current_approver'])

            OrgApprovalLog.objects.create(
                organisation=org,
                actor=request.user,
                action=OrgApprovalLog.ACTION_FORWARDED,
                note='Organisation submitted for approval.',
            )

        if first_approver:
            notify(
                first_approver,
                Notification.TYPE_REFERRAL_REQUEST,
                'New organisation approval needed',
                f'{request.user.full_name} submitted "{org.name}" for approval.',
            )

        return Response(
            OrganisationSerializer(org, context={'request': request}).data,
            status=status.HTTP_201_CREATED
        )


class MyOrganisationsView(generics.ListAPIView):
    """GET /api/work/my-organisations/ — organisations owned by current user."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = OrganisationSerializer

    def get_queryset(self):
        return Organisation.objects.filter(owner=self.request.user).select_related(
            'category', 'area', 'current_approver'
        ).prefetch_related('approval_logs__actor')


class OrganisationDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class   = OrganisationSerializer

    def get_queryset(self):
        return Organisation.objects.select_related(
            'owner', 'category', 'area', 'current_approver'
        ).prefetch_related('approval_logs__actor')

    def update(self, request, *args, **kwargs):
        org = self.get_object()
        # Only owner or admin can edit
        if org.owner != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)
        return super().update(request, *args, **kwargs)


class PendingOrgApprovalsView(generics.ListAPIView):
    """
    GET /api/work/organisations/pending/
    Leaders see orgs assigned to them; admins see all pending.
    """
    permission_classes = (IsAuthenticated,)
    serializer_class   = OrganisationSerializer

    def get_queryset(self):
        user = self.request.user
        qs = Organisation.objects.select_related(
            'owner', 'category', 'area', 'current_approver'
        ).prefetch_related('approval_logs__actor')

        if user.role in ('admin', 'super_admin'):
            return qs.filter(status='pending')
        return qs.filter(status='pending', current_approver=user)


class OrgApproveView(views.APIView):
    """POST /api/work/organisations/<pk>/approve/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        try:
            org = Organisation.objects.select_related('owner', 'current_approver').get(pk=pk)
        except Organisation.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if org.current_approver != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)

        if org.status != Organisation.STATUS_PENDING:
            return Response({'detail': 'Already processed.'}, status=400)

        next_approver = _get_next_approver(request.user)

        with transaction.atomic():
            OrgApprovalLog.objects.create(
                organisation=org,
                actor=request.user,
                action=OrgApprovalLog.ACTION_APPROVED,
                note=request.data.get('note', ''),
            )

            if next_approver:
                # Forward up the chain
                org.current_approver = next_approver
                org.save(update_fields=['current_approver'])

                OrgApprovalLog.objects.create(
                    organisation=org,
                    actor=request.user,
                    action=OrgApprovalLog.ACTION_FORWARDED,
                    note=f'Forwarded to {next_approver.full_name}.',
                )
                notify(
                    next_approver,
                    Notification.TYPE_REFERRAL_REQUEST,
                    'Organisation approval needed',
                    f'"{org.name}" has been forwarded to you for approval.',
                )
                notify(
                    org.owner,
                    Notification.TYPE_REFERRAL_REQUEST,
                    'Organisation under review',
                    f'Your organisation "{org.name}" is being reviewed at a higher level.',
                )
                return Response({'detail': 'Forwarded to next approver.'})
            else:
                # Final approval
                org.status      = Organisation.STATUS_APPROVED
                org.approved_at = timezone.now()
                org.current_approver = None
                org.save(update_fields=['status', 'approved_at', 'current_approver'])

        notify(
            org.owner,
            Notification.TYPE_REFERRAL_REQUEST,
            'Organisation approved!',
            f'Your organisation "{org.name}" has been approved and is now live.',
        )
        return Response({'detail': 'Organisation approved successfully.'})


class OrgRejectView(views.APIView):
    """POST /api/work/organisations/<pk>/reject/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        try:
            org = Organisation.objects.select_related('owner', 'current_approver').get(pk=pk)
        except Organisation.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if org.current_approver != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)

        if org.status != Organisation.STATUS_PENDING:
            return Response({'detail': 'Already processed.'}, status=400)

        reason = request.data.get('rejection_reason', '').strip()
        if not reason:
            return Response({'detail': 'Rejection reason is required.'}, status=400)

        with transaction.atomic():
            org.status           = Organisation.STATUS_REJECTED
            org.rejection_reason = reason
            org.rejected_at      = timezone.now()
            org.current_approver = None
            org.save(update_fields=['status', 'rejection_reason', 'rejected_at', 'current_approver'])

            OrgApprovalLog.objects.create(
                organisation=org,
                actor=request.user,
                action=OrgApprovalLog.ACTION_REJECTED,
                note=reason,
            )

        notify(
            org.owner,
            Notification.TYPE_REFERRAL_REQUEST,
            'Organisation not approved',
            f'Your organisation "{org.name}" was rejected. Reason: {reason}',
        )
        return Response({'detail': 'Organisation rejected.'})


# ── Org Posts ──────────────────────────────────────────────────────────────

class OrgPostListCreateView(generics.ListCreateAPIView):
    """
    GET  /api/work/posts/?org=<id>&post_type=job&area=<id>
    POST /api/work/posts/   — org owner creates a post
    """
    permission_classes = (IsAuthenticated,)
    serializer_class   = OrgPostSerializer

    def get_queryset(self):
        qs = OrgPost.objects.filter(is_active=True).select_related(
            'organisation'
        ).prefetch_related('target_areas')

        org_id    = self.request.query_params.get('org')
        post_type = self.request.query_params.get('post_type')
        area_id   = self.request.query_params.get('area')

        if org_id:
            qs = qs.filter(organisation_id=org_id)
        if post_type:
            qs = qs.filter(post_type=post_type)
        if area_id:
            # Posts targeting this area, or all-zone posts
            qs = qs.filter(
                models_Q(zone_type='all') |
                models_Q(zone_type='specific', target_areas__id=area_id)
            ).distinct()
        return qs

    def create(self, request, *args, **kwargs):
        org_id = request.data.get('organisation')
        try:
            org = Organisation.objects.get(pk=org_id, owner=request.user, status='approved')
        except Organisation.DoesNotExist:
            return Response(
                {'detail': 'Organisation not found or not approved.'},
                status=status.HTTP_403_FORBIDDEN
            )

        serializer = OrgPostSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            post = serializer.save(organisation=org)

            # Send zone notifications
            self._send_zone_notifications(post)

        return Response(
            OrgPostSerializer(post, context={'request': request}).data,
            status=status.HTTP_201_CREATED
        )

    def _send_zone_notifications(self, post):
        from accounts.models import User
        from django.db.models import Q

        title   = f'New {post.get_post_type_display()} post: {post.title}'
        message = f'{post.organisation.name} posted: {post.title}'

        if post.zone_type == OrgPost.ZONE_ALL:
            recipients = User.objects.filter(is_active=True).exclude(id=post.organisation.owner_id)
        else:
            target_area_ids = post.target_areas.values_list('id', flat=True)
            recipients = User.objects.filter(
                is_active=True,
                area_id__in=target_area_ids
            ).exclude(id=post.organisation.owner_id)

        notifications = [
            Notification(
                recipient=user,
                notification_type=Notification.TYPE_TICKET_PUBLISHED,
                title=title,
                message=message,
            )
            for user in recipients
        ]
        try:
            Notification.objects.bulk_create(notifications, batch_size=500)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Failed to bulk-create zone notifications for post %s', post.id)


class OrgPostDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET/PATCH/DELETE /api/work/posts/<pk>/"""
    permission_classes = (IsAuthenticated,)
    serializer_class   = OrgPostSerializer

    def get_queryset(self):
        return OrgPost.objects.select_related('organisation').prefetch_related('target_areas')

    def update(self, request, *args, **kwargs):
        post = self.get_object()
        if post.organisation.owner != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)
        kwargs['partial'] = True
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        post = self.get_object()
        if post.organisation.owner != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=403)
        post.is_active = False
        post.save(update_fields=['is_active'])
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Job Applications ───────────────────────────────────────────────────────

class JobApplicationCreateView(views.APIView):
    """POST /api/work/posts/<post_id>/apply/"""
    permission_classes = (IsAuthenticated,)

    def post(self, request, post_id):
        try:
            post = OrgPost.objects.select_related('organisation__owner').get(
                pk=post_id, post_type=OrgPost.POST_JOB, is_active=True
            )
        except OrgPost.DoesNotExist:
            return Response({'detail': 'Job post not found.'}, status=404)

        if JobApplication.objects.filter(post=post, applicant=request.user).exists():
            return Response({'detail': 'You have already applied to this job.'}, status=400)

        serializer = JobApplicationSerializer(
            data=request.data, context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        application = serializer.save(post=post, applicant=request.user)

        # Notify org owner
        notify(
            post.organisation.owner,
            Notification.TYPE_MEMBER_REQUEST,
            f'New application for "{post.title}"',
            f'{request.user.full_name} applied to your job post.',
        )

        return Response(
            JobApplicationSerializer(application, context={'request': request}).data,
            status=status.HTTP_201_CREATED
        )


class PostApplicationsListView(generics.ListAPIView):
    """GET /api/work/posts/<post_id>/applications/ — org owner sees all applicants."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = JobApplicationSerializer

    def get_queryset(self):
        post_id = self.kwargs['post_id']
        try:
            post = OrgPost.objects.select_related('organisation__owner').get(pk=post_id)
        except OrgPost.DoesNotExist:
            return JobApplication.objects.none()

        # Only org owner or admin can see applicants
        user = self.request.user
        if post.organisation.owner != user and user.role not in ('admin', 'super_admin'):
            return JobApplication.objects.none()

        return JobApplication.objects.filter(post=post).select_related('applicant')


class ApplicationStatusUpdateView(views.APIView):
    """PATCH /api/work/applications/<pk>/status/ — org owner updates application status."""
    permission_classes = (IsAuthenticated,)

    def patch(self, request, pk):
        try:
            application = JobApplication.objects.select_related(
                'post__organisation__owner', 'applicant'
            ).get(pk=pk)
        except JobApplication.DoesNotExist:
            return Response({'detail': 'Not found.'}, status=404)

        if (application.post.organisation.owner != request.user and
                request.user.role not in ('admin', 'super_admin')):
            return Response({'detail': 'Permission denied.'}, status=403)

        new_status = request.data.get('status')
        valid_statuses = [s[0] for s in JobApplication.STATUS_CHOICES]
        if new_status not in valid_statuses:
            return Response({'detail': f'Invalid status. Choose from {valid_statuses}'}, status=400)

        application.status = new_status
        application.save(update_fields=['status'])

        notify(
            application.applicant,
            Notification.TYPE_TICKET_PUBLISHED,
            f'Application update: {application.post.title}',
            f'Your application status has been updated to "{new_status}".',
        )

        return Response({'detail': 'Status updated.'})

class MyApplicationsView(generics.ListAPIView):
    """GET /api/work/my-applications/ — all job applications submitted by current user."""
    permission_classes = (IsAuthenticated,)
    serializer_class   = JobApplicationSerializer

    def get_queryset(self):
        return JobApplication.objects.filter(
            applicant=self.request.user
        ).select_related('post__organisation').order_by('-applied_at')