from rest_framework import generics, status, views
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from django.contrib.auth import get_user_model
from django.db import transaction

from .models import ReferralRequest, NavbarPermission
from .serializers import (
    ReferralRequestCreateSerializer, ReferralRequestListSerializer,
    ReferralApproveSerializer, ReferralRejectSerializer,
    NavbarPermissionSerializer,
)
from .utils import generate_referral_code, validate_referral_link, get_allowed_roles_for_referrer
from accounts.permissions import IsAdmin, IsAdminOrLeader, IsNotBeneficiary
from notifications.models import Notification
from notifications.utils import safe_notify

User = get_user_model()


class ValidateReferralLinkView(views.APIView):
    """GET /api/referrals/validate/?code=<referral_code>
    Returns referrer info and allowed roles. Used before showing the registration form.
    """
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'referral_validate'

    def get(self, request):
        code = request.query_params.get('code', '').strip()
        if not code:
            return Response({'detail': 'Referral code is required.'}, status=status.HTTP_400_BAD_REQUEST)

        referrer, error = validate_referral_link(code)
        if error:
            return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

        allowed_roles = get_allowed_roles_for_referrer(referrer.role)
        return Response({
            'referrer_name': referrer.full_name,
            'referrer_role': referrer.role,
            'allowed_roles': allowed_roles,
            'area': {
                'id': referrer.area.id,
                'name': referrer.area.name,
                'pin_code': referrer.area.pin_code,
                'district': referrer.area.district.name,
                'state': referrer.area.district.state.name,
                'country': referrer.area.district.state.country.name,
            } if referrer.area else None,
        })


class ReferralRegisterView(views.APIView):
    """POST /api/referrals/register/
    Submit registration form after clicking a referral link.
    Creates a ReferralRequest (pending) — not a User yet.
    """
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'referral_register'
    parser_classes_list = None

    def post(self, request):
        from rest_framework.parsers import MultiPartParser, FormParser
        serializer = ReferralRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        referrer = data['referrer']

        # For admin referrals, area comes from request data (admin can refer to any area)
        # For leader/member referrals, area is always their own area (locked)
        if referrer.role in ('admin', 'super_admin'):
            area_id = request.data.get('area')
            if area_id:
                from geo.models import Area as AreaModel
                try:
                    referrer_area = AreaModel.objects.get(pk=area_id)
                except AreaModel.DoesNotExist:
                    return Response({'area': 'Invalid area.'}, status=status.HTTP_400_BAD_REQUEST)
            elif referrer.area:
                referrer_area = referrer.area
            else:
                return Response({'area': 'Please select an area for this referral.'}, status=status.HTTP_400_BAD_REQUEST)
            # Will check leader uniqueness at approve time
        else:
            referrer_area = referrer.area

        import hashlib
        from django.contrib.auth.hashers import make_password
        password_hash = make_password(data['password'])

        ref_request = ReferralRequest.objects.create(
            referrer=referrer,
            full_name=data['full_name'],
            email=data['email'],
            mobile=data['mobile'],
            age=data.get('age'),
            dob=data.get('dob'),
            gender=data.get('gender', ''),
            blood_group=data.get('blood_group', ''),
            street=data.get('street', ''),
            address=data.get('address', ''),
            primary_contact=data.get('primary_contact', ''),
            profile_photo=data.get('profile_photo'),
            id_proof=data.get('id_proof'),
            password_hash=password_hash,
            area=referrer_area,
        )

        # Notify referrer
        safe_notify(
            recipient=referrer,
            notification_type=Notification.TYPE_REFERRAL_REQUEST,
            title='New referral request',
            message=f'{data["full_name"]} has submitted a registration request via your referral link.',
            referral_request=ref_request,
        )

        # Also notify all admins (visible but not actionable by them)
        admins = User.objects.filter(role__in=['admin', 'super_admin'], is_active=True)
        for admin in admins:
            safe_notify(
                recipient=admin,
                notification_type=Notification.TYPE_REFERRAL_REQUEST,
                title='New referral request (info)',
                message=f'{data["full_name"]} registered via {referrer.full_name}\'s link. Pending {referrer.role} approval.',
                referral_request=ref_request,
            )

        return Response(
            {'detail': 'Registration submitted. Please wait for approval from your referrer.'},
            status=status.HTTP_201_CREATED
        )


class ReferralRequestListView(generics.ListAPIView):
    """
    Admin sees all requests.
    Leader and Member see requests where they are the referrer.
    Members can only refer beneficiaries so they also see those requests.
    """
    permission_classes = (IsAuthenticated, IsNotBeneficiary)
    serializer_class = ReferralRequestListSerializer

    def get_queryset(self):
        user = self.request.user
        qs = ReferralRequest.objects.select_related('referrer', 'area').order_by('-created_at')
        if user.role in ('admin', 'super_admin'):
            return qs
        # Leader and Member: only see requests they referred
        return qs.filter(referrer=user)


class ReferralApproveView(views.APIView):
    """POST /api/referrals/<pk>/approve/  — Leader only."""
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        try:
            ref_request = ReferralRequest.objects.get(pk=pk)
        except ReferralRequest.DoesNotExist:
            return Response({'detail': 'Request not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Only the referrer (leader/member) can approve their own requests
        if ref_request.referrer != request.user:
            return Response({'detail': 'You can only approve your own referral requests.'}, status=status.HTTP_403_FORBIDDEN)

        if ref_request.status != ReferralRequest.STATUS_PENDING:
            return Response({'detail': 'This request has already been processed.'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ReferralApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        intended_role = serializer.validated_data['intended_role']

        allowed = get_allowed_roles_for_referrer(request.user.role)
        if intended_role not in allowed:
            return Response(
                {'detail': f'You cannot assign the role "{intended_role}".'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Block second leader per area
        if intended_role == 'leader' and ref_request.area.has_leader():
            return Response(
                {'detail': 'This area already has a leader.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            ref_request.status = ReferralRequest.STATUS_APPROVED
            ref_request.intended_role = intended_role
            ref_request.save()

            referral_code, referral_token = generate_referral_code(intended_role, ref_request.area)

            user = User.objects.create(
                email=ref_request.email,
                mobile=ref_request.mobile,
                full_name=ref_request.full_name,
                role=intended_role,
                age=ref_request.age,
                dob=ref_request.dob,
                gender=ref_request.gender,
                blood_group=ref_request.blood_group,
                street=ref_request.street,
                address=ref_request.address,
                primary_contact=ref_request.primary_contact,
                profile_photo=ref_request.profile_photo,
                id_proof=ref_request.id_proof,
                area=ref_request.area,
                referred_by=ref_request.referrer,
                referral_code=referral_code,
                referral_token=referral_token,
                is_active=True,
            )
            user.password = ref_request.password_hash
            user.save(update_fields=['password'])

            ref_request.created_user = user
            ref_request.save(update_fields=['created_user'])

        # If approved as leader — create LeaderProfile
        if intended_role == 'leader':
            try:
                from hierarchy.models import LeaderLevel, LeaderProfile
                # Default to level 1 (lowest) — admin can reassign later
                default_level = LeaderLevel.objects.order_by('level_order').first()
                if default_level and ref_request.area:
                    # Auto-assign parent
                    parent_profile = None
                    if default_level.parent_level:
                        parent_profile = LeaderProfile.objects.filter(
                            leader_level=default_level.parent_level,
                            user__area=ref_request.area,
                            is_active=True
                        ).first()
                        if not parent_profile:
                            parent_profile = LeaderProfile.objects.filter(
                                leader_level=default_level.parent_level,
                                user__area__district=ref_request.area.district,
                                is_active=True
                            ).first()

                    LeaderProfile.objects.get_or_create(
                        user=user,
                        defaults={
                            'leader_level': default_level,
                            'parent_leader': parent_profile,
                        }
                    )
            except Exception:
                pass

        safe_notify(
            recipient=user,
            notification_type=Notification.TYPE_REFERRAL_REQUEST,
            title='Welcome to V2L!',
            message=f'Your registration has been approved. Your referral code is {referral_code}.',
        )

        return Response({
            'detail': 'User approved and account created.',
            'referral_code': referral_code,
            'user_id': user.id,
        })


class ReferralRejectView(views.APIView):
    """POST /api/referrals/<pk>/reject/ — referrer or admin can reject"""
    permission_classes = (IsAuthenticated, IsNotBeneficiary)

    def post(self, request, pk):
        try:
            ref_request = ReferralRequest.objects.get(pk=pk)
        except ReferralRequest.DoesNotExist:
            return Response({'detail': 'Request not found.'}, status=status.HTTP_404_NOT_FOUND)

        if ref_request.referrer != request.user and request.user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        if ref_request.status != ReferralRequest.STATUS_PENDING:
            return Response({'detail': 'This request has already been processed.'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ReferralRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ref_request.status = ReferralRequest.STATUS_REJECTED
        ref_request.rejection_reason = serializer.validated_data['rejection_reason']
        ref_request.save()

        return Response({'detail': 'Referral request rejected.'})


class MyReferralLinkView(views.APIView):
    """GET /api/referrals/my-link/ — returns the user's referral link."""
    permission_classes = (IsAuthenticated, IsNotBeneficiary)

    def get(self, request):
        from django.db import transaction
        from django.utils import timezone
        user = request.user

        # Auto-generate if missing (e.g. admin created via Django admin)
        if not user.referral_code:
            if user.area:
                with transaction.atomic():
                    user.referral_code, user.referral_token = generate_referral_code(user.role, user.area)
                    user.save(update_fields=['referral_code', 'referral_token'])
            elif user.role in ('admin', 'super_admin'):
                today = timezone.localdate()
                date_str = today.strftime('%Y_%m_%d')
                from accounts.models import User as UserModel
                count = UserModel.objects.filter(role=user.role, referral_code__isnull=False).count()
                prefix = 'A' if user.role == 'admin' else 'SA'
                user.referral_code = f"{date_str}_{prefix}{count + 1:02d}"
                user.save(update_fields=['referral_code'])
            else:
                return Response(
                    {'detail': 'Cannot generate referral code without an area assigned.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        from referrals.token_utils import get_referral_display, ensure_token
        # Ensure token exists (backfill for old users)
        ensure_token(user)
        user.refresh_from_db(fields=['referral_token'])
        info = get_referral_display(user, request.user)
        return Response({
            'referral_code': info['display_code'],
            'referral_token': info['referral_token'],
            'referral_link': info['referral_link'],
            'allowed_roles': get_allowed_roles_for_referrer(user.role),
        })


class ReferralTreeView(views.APIView):
    """GET /api/referrals/tree/<user_id>/ — Admin sees full tree, others see their own."""
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk=None):
        user = request.user
        if pk and user.role in ('admin', 'super_admin'):
            try:
                target = User.objects.get(pk=pk)
            except User.DoesNotExist:
                return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)
        else:
            target = user

        show_real_code = (user.role == 'super_admin')
        tree = self._build_tree(target, show_real_code)
        return Response(tree)

    def _build_tree(self, root_user, show_real_code: bool) -> dict:
        """
        Build the full referral tree using an explicit stack — zero recursion.
        Pre-fetches all users in ONE query, then assembles the tree in memory.
        """
        # Step 1: fetch every referred user across the whole platform in one query
        all_users = list(
            User.objects.filter(
                referred_by__isnull=False
            ).values(
                'id', 'full_name', 'role', 'is_active',
                'star_count', 'tickets_rated', 'date_joined',
                'referral_code', 'referral_token', 'referred_by_id'
            ).order_by('date_joined')
        )

        # Step 2: build parent→children map from flat list
        children_map = {}
        for u in all_users:
            pid = u['referred_by_id']
            children_map.setdefault(pid, []).append(u)

        # Step 3: make a plain dict for the root user
        def make_node(u, is_model_instance=False):
            if is_model_instance:
                return {
                    'id': u.id,
                    'full_name': u.full_name,
                    'role': u.role,
                    'is_active': u.is_active,
                    'star_count': u.star_count,
                    'tickets_rated': u.tickets_rated,
                    'date_joined': u.date_joined.isoformat() if u.date_joined else None,
                    'referral_token': u.referral_token,
                    'referral_code': u.referral_code if show_real_code else None,
                    'children': [],
                }
            return {
                'id': u['id'],
                'full_name': u['full_name'],
                'role': u['role'],
                'is_active': u['is_active'],
                'star_count': u['star_count'],
                'tickets_rated': u['tickets_rated'],
                'date_joined': u['date_joined'].isoformat() if u['date_joined'] else None,
                'referral_token': u['referral_token'],
                'referral_code': u['referral_code'] if show_real_code else None,
                'children': [],
            }

        # Step 4: iterative stack-based tree assembly — no Python recursion at all
        root_node = make_node(root_user, is_model_instance=True)

        # node_dict_map: id → node dict (so we can attach children by id)
        node_dict_map = {root_user.id: root_node}

        # Stack holds (parent_node_dict, list_of_child_dicts_from_map)
        stack = [(root_node, children_map.get(root_user.id, []))]

        visited = {root_user.id}  # guard against circular data

        while stack:
            parent_node, child_dicts = stack.pop()
            for child_data in child_dicts:
                cid = child_data['id']
                if cid in visited:
                    continue  # skip circular reference
                visited.add(cid)
                child_node = make_node(child_data)
                parent_node['children'].append(child_node)
                node_dict_map[cid] = child_node
                grandchildren = children_map.get(cid, [])
                if grandchildren:
                    stack.append((child_node, grandchildren))

        return root_node


# ── Navbar Permissions ────────────────────────────────────────────────────────

class NavbarPermissionListView(generics.ListCreateAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class = NavbarPermissionSerializer
    queryset = NavbarPermission.objects.all()
    filterset_fields = ('role',)


class NavbarPermissionDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class = NavbarPermissionSerializer
    queryset = NavbarPermission.objects.all()


class MyNavbarPermissionsView(views.APIView):
    """GET /api/referrals/navbar-permissions/me/ — returns permissions for current user's role."""
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        perms = NavbarPermission.objects.filter(role=request.user.role)
        serializer = NavbarPermissionSerializer(perms, many=True)
        return Response(serializer.data)