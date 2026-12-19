from rest_framework import generics, status, views
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
from rest_framework.throttling import ScopedRateThrottle
from django.contrib.auth import get_user_model
from django.conf import settings
from django.middleware.csrf import get_token
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser

from .serializers import (
    UserProfileSerializer, UserProfileUpdateSerializer, AdminUserUpdateSerializer,
    ChangePasswordSerializer, AdminUserListSerializer,
    AdminToggleActiveSerializer, CreateAdminSerializer,
)
from .permissions import IsAdmin, IsSuperAdmin
from .authentication import CookieJWTAuthentication, portal_cookie_name

User = get_user_model()


class LoginView(TokenObtainPairView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'login'

    def post(self, request, *args, **kwargs):
        CookieJWTAuthentication._enforce_csrf(request)
        # SimpleJWT already authenticated and loaded this user. Reuse it.
        serializer = self.get_serializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except TokenError as exc:
            raise InvalidToken(exc.args[0]) from exc
        response = Response(serializer.validated_data, status=status.HTTP_200_OK)
        response['Cache-Control'] = 'no-store'
        if response.status_code == 200:
            user = serializer.user
            if not user.is_active:
                return Response(
                    {'detail': 'Your account is inactive. Please contact the administrator.'},
                    status=status.HTTP_403_FORBIDDEN
                )
            if request.headers.get('X-V2L-Portal') == 'admin' and user.role not in ('admin', 'super_admin'):
                return Response(
                    {'detail': 'Access denied. This portal is for admins only.'},
                    status=status.HTTP_403_FORBIDDEN,
                )
            # Build leader level info if applicable
            leader_level_info = None
            if user.role == 'leader':
                from hierarchy.models import LeaderProfile
                try:
                    lp = LeaderProfile.objects.select_related('leader_level', 'parent_leader__user').get(user=user)
                    leader_level_info = {
                        'id': lp.leader_level.id,
                        'name': lp.leader_level.name,
                        'short_name': lp.leader_level.short_name,
                        'level_order': lp.leader_level.level_order,
                        'color': lp.leader_level.color,
                        'member_threshold': lp.leader_level.member_threshold,
                        'parent_leader_name': lp.parent_leader.user.full_name if lp.parent_leader else None,
                        'personal_stars': lp.personal_stars,
                        'performance_stars': lp.performance_stars,
                    }
                except LeaderProfile.DoesNotExist:
                    import logging
                    logging.getLogger(__name__).warning(
                        'Leader %s has no LeaderProfile; login continued without level details.',
                        user.pk,
                    )

            response.set_cookie(
                portal_cookie_name(request, 'AUTH_COOKIE'),
                response.data['access'],
                max_age=int(settings.SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'].total_seconds()),
                httponly=True,
                secure=settings.SIMPLE_JWT['AUTH_COOKIE_SECURE'],
                samesite=settings.SIMPLE_JWT['AUTH_COOKIE_SAMESITE'],
                path=settings.SIMPLE_JWT['AUTH_COOKIE_PATH'],
            )
            response.set_cookie(
                portal_cookie_name(request, 'REFRESH_COOKIE'),
                response.data['refresh'],
                max_age=int(settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'].total_seconds()),
                httponly=True,
                secure=settings.SIMPLE_JWT['AUTH_COOKIE_SECURE'],
                samesite=settings.SIMPLE_JWT['AUTH_COOKIE_SAMESITE'],
                path=settings.SIMPLE_JWT['REFRESH_COOKIE_PATH'],
            )
            response.data = {'user': {
                'id': user.id,
                'full_name': user.full_name,
                'email': user.email,
                # Create Team (and other current-user forms) need the logged-in
                # account's real mobile number.  Seeded/older sessions could
                # already have it cached from /auth/profile/, but a freshly
                # created beneficiary only had this LoginView payload, which
                # previously omitted `mobile` and left the auth-store user
                # incomplete.  Keep the existing login contract and add the
                # missing field from the same authenticated User row.
                'mobile': user.mobile,
                'role': user.role,
                'referral_code': user.referral_code,
                'referral_token': user.referral_token,
                'profile_photo': request.build_absolute_uri(user.profile_photo.url) if user.profile_photo else None,
                'leader_level': leader_level_info,
            }}
        return response


class RefreshCookieView(TokenRefreshView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'login'

    def get_serializer(self, *args, **kwargs):
        data = kwargs.get('data')
        if isinstance(data, dict) and not data.get('refresh'):
            kwargs['data'] = {
                **data,
                'refresh': self.request.COOKIES.get(portal_cookie_name(self.request, 'REFRESH_COOKIE')),
            }
        return super().get_serializer(*args, **kwargs)

    def post(self, request, *args, **kwargs):
        CookieJWTAuthentication._enforce_csrf(request)
        response = super().post(request, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        if response.status_code == 200:
            response.set_cookie(
                portal_cookie_name(request, 'AUTH_COOKIE'),
                response.data['access'],
                max_age=int(settings.SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'].total_seconds()),
                httponly=True,
                secure=settings.SIMPLE_JWT['AUTH_COOKIE_SECURE'],
                samesite=settings.SIMPLE_JWT['AUTH_COOKIE_SAMESITE'],
                path=settings.SIMPLE_JWT['AUTH_COOKIE_PATH'],
            )
            if 'refresh' in response.data:
                response.set_cookie(
                    portal_cookie_name(request, 'REFRESH_COOKIE'),
                    response.data['refresh'],
                    max_age=int(settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'].total_seconds()),
                    httponly=True,
                    secure=settings.SIMPLE_JWT['AUTH_COOKIE_SECURE'],
                    samesite=settings.SIMPLE_JWT['AUTH_COOKIE_SAMESITE'],
                    path=settings.SIMPLE_JWT['REFRESH_COOKIE_PATH'],
                )
            response.data = {'detail': 'Session refreshed.'}
        return response


class CsrfCookieView(views.APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request):
        response = Response({'detail': 'CSRF cookie set.'})
        response['Cache-Control'] = 'no-store'
        response.set_cookie(
            settings.CSRF_COOKIE_NAME,
            get_token(request),
            secure=settings.CSRF_COOKIE_SECURE,
            samesite=settings.CSRF_COOKIE_SAMESITE,
            httponly=False,
            path='/',
        )
        return response


class LogoutView(views.APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request):
        CookieJWTAuthentication._enforce_csrf(request)
        raw_token = request.COOKIES.get(
            portal_cookie_name(request, 'REFRESH_COOKIE'),
            request.data.get('refresh'),
        )
        try:
            token = RefreshToken(raw_token) if raw_token else None
        except (KeyError, TypeError, ValueError, TokenError):
            # Missing, expired or already-blacklisted refresh token: there is
            # no usable refresh session to revoke. Still remove both cookies.
            token = None
        if token is not None:
            # Do not swallow database failures during revocation.
            token.blacklist()
        response = Response({'detail': 'Logged out successfully.'})
        response['Cache-Control'] = 'no-store'
        response.delete_cookie(portal_cookie_name(request, 'AUTH_COOKIE'), path=settings.SIMPLE_JWT['AUTH_COOKIE_PATH'])
        response.delete_cookie(portal_cookie_name(request, 'REFRESH_COOKIE'), path=settings.SIMPLE_JWT['REFRESH_COOKIE_PATH'])
        return response


class ProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return UserProfileUpdateSerializer
        return UserProfileSerializer

    def get_object(self):
        return self.request.user


class ChangePasswordView(views.APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        if not user.check_password(serializer.validated_data['old_password']):
            return Response({'old_password': 'Incorrect password.'}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(serializer.validated_data['new_password'])
        user.save()
        from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
        for outstanding_token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=outstanding_token)
        response = Response({'detail': 'Password updated successfully. Please sign in again.'})
        response.delete_cookie(portal_cookie_name(request, 'AUTH_COOKIE'), path=settings.SIMPLE_JWT['AUTH_COOKIE_PATH'])
        response.delete_cookie(portal_cookie_name(request, 'REFRESH_COOKIE'), path=settings.SIMPLE_JWT['REFRESH_COOKIE_PATH'])
        return response


# ── Admin: Create Admin (Super Admin only) ────────────────────────────────────

class CreateAdminView(views.APIView):
    """
    POST /api/auth/admins/create/
    Admin creates any user role directly (no referral flow needed).
    Super Admin can create Admins. Admin can create Leader/Member/Beneficiary.
    Auto-generates referral code for roles that get one.
    """
    permission_classes = (IsAuthenticated, IsAdmin)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def post(self, request):
        serializer = CreateAdminSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        requested_role = request.data.get('role', 'leader')
        current_user = request.user

        # Permission check: only super_admin can create admins
        if requested_role == 'admin' and current_user.role != 'super_admin':
            return Response(
                {'detail': 'Only Super Admin can create Admin accounts.'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Validate role
        valid_roles = ['admin', 'leader', 'member', 'beneficiary']
        if requested_role not in valid_roles:
            return Response({'role': f'Invalid role. Must be one of: {valid_roles}'}, status=status.HTTP_400_BAD_REQUEST)

        # Validate area
        from geo.models import Area
        area_id = data.get('area')
        area = None
        if area_id:
            try:
                area = Area.objects.get(pk=area_id)
            except Area.DoesNotExist:
                return Response({'area': 'Area not found.'}, status=status.HTTP_400_BAD_REQUEST)

        leader_level_id = request.data.get('leader_level_id')

        # Block second leader in same area at the same level only
        if requested_role == 'leader':
            if not area:
                return Response({'area': 'Area is required for Leader.'}, status=status.HTTP_400_BAD_REQUEST)
            if not leader_level_id:
                return Response({'leader_level_id': 'Leader level is required for Leader.'}, status=status.HTTP_400_BAD_REQUEST)

            from hierarchy.models import LeaderLevel
            try:
                leader_level = LeaderLevel.objects.get(pk=leader_level_id)
            except LeaderLevel.DoesNotExist:
                return Response({'leader_level_id': 'Leader level not found.'}, status=status.HTTP_400_BAD_REQUEST)

            if area.has_leader(leader_level):
                return Response(
                    {'detail': f'Area "{area.name}" already has a {leader_level.name} leader.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Area required for member and beneficiary
        if requested_role in ('member', 'beneficiary') and not area:
            return Response({'area': 'Area is required.'}, status=status.HTTP_400_BAD_REQUEST)

        from django.utils import timezone
        from django.db import transaction
        from referrals.utils import generate_referral_code

        with transaction.atomic():
            # Generate referral code BEFORE creating the user
            # so the count doesn't include the new user itself
            referral_code = None
            if requested_role != 'beneficiary':
                if area:
                    # Uses new user's area + role + today's date
                    referral_code, referral_token = generate_referral_code(requested_role, area)
                else:
                    from referrals.token_utils import generate_referral_token
                    today = timezone.localdate()
                    date_str = today.strftime('%Y_%m_%d')
                    count = User.objects.filter(
                        role=requested_role, referral_code__isnull=False
                    ).count()
                    prefix = {'admin': 'A', 'leader': 'L', 'member': 'M'}.get(requested_role, 'X')
                    referral_code = f"{date_str}_{prefix}{count + 1:02d}"
                    referral_token = generate_referral_token()

            user = User(
                email=data['email'],
                mobile=data['mobile'],
                full_name=data['full_name'],
                role=requested_role,
                age=data.get('age'),
                dob=data.get('dob'),
                gender=data.get('gender', ''),
                blood_group=data.get('blood_group', ''),
                area=area,
                is_active=True,
                is_staff=(requested_role == 'admin'),
                referred_by=None,
                referral_code=referral_code,
                referral_token=referral_token if referral_code else None,
            )
            user.set_password(data['password'])
            user.save()

            if requested_role == 'leader':
                from hierarchy.models import LeaderProfile
                parent_leader_profile = None
                if leader_level.parent_level and area:
                    parent_leader_profile = LeaderProfile.objects.filter(
                        leader_level=leader_level.parent_level,
                        user__area=area,
                        is_active=True
                    ).first()

                    # If not in same area, search broader (district, state)
                    if not parent_leader_profile:
                        parent_leader_profile = LeaderProfile.objects.filter(
                            leader_level=leader_level.parent_level,
                            user__area__district=area.district,
                            is_active=True
                        ).first()

                LeaderProfile.objects.create(
                    user=user,
                    leader_level=leader_level,
                    parent_leader=parent_leader_profile,
                    personal_stars=0,
                    performance_stars=0,
                )

        # Notify the new user
        from notifications.models import Notification
        from notifications.utils import safe_notify
        safe_notify(
            recipient=user,
            notification_type=Notification.TYPE_REFERRAL_REQUEST,
            title=f'Welcome to V2L!',
            message=f'Your account has been created as {requested_role}.'
                    + (f' Your referral code is {referral_code}.' if referral_code else ''),
        )

        return Response({
            'detail': f'{requested_role.capitalize()} created successfully.',
            'user_id': user.id,
            'referral_code': referral_code,
        }, status=status.HTTP_201_CREATED)


# ── Admin: User Management ────────────────────────────────────────────────────

class AdminUserListView(generics.ListAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    serializer_class = AdminUserListSerializer
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ('role', 'is_active', 'area')
    search_fields = ('full_name', 'email', 'mobile', 'referral_code')
    ordering_fields = ('date_joined', 'full_name', 'role')
    ordering = ('-date_joined',)

    def get_queryset(self):
        return User.objects.exclude(role='super_admin').select_related('area', 'referred_by').prefetch_related('leader_profile__leader_level')


class AdminUserDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = (IsAuthenticated, IsAdmin)
    parser_classes = (MultiPartParser, FormParser, JSONParser)
    queryset = User.objects.exclude(role='super_admin').select_related('area', 'referred_by').prefetch_related('leader_profile__leader_level')

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.user.role != 'super_admin':
            queryset = queryset.exclude(role='admin')
        return queryset

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return AdminUserUpdateSerializer
        return UserProfileSerializer


class AdminToggleUserActiveView(views.APIView):
    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, pk):
        try:
            user = User.objects.get(pk=pk)
        except User.DoesNotExist:
            return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

        if user.role == 'super_admin':
            return Response({'detail': 'Cannot modify super admin.'}, status=status.HTTP_403_FORBIDDEN)
        if user.role == 'admin' and request.user.role != 'super_admin':
            return Response({'detail': 'Only Super Admin can modify Admin accounts.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = AdminToggleActiveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user.is_active = serializer.validated_data['is_active']
        user.inactive_reason = serializer.validated_data.get('reason', '')
        user.save(update_fields=['is_active', 'inactive_reason'])

        from notifications.utils import safe_notify
        if not user.is_active:
            safe_notify(
                recipient=user,
                notification_type='referral_request',
                title='Your account has been deactivated',
                message=f"Reason: {user.inactive_reason}",
            )

        status_word = 'activated' if user.is_active else 'deactivated'
        return Response({'detail': f'User {status_word} successfully.'})


# ── Fix: Ensure referral code exists for any admin/leader/member missing one ──

class EnsureReferralCodeView(views.APIView):
    """
    POST /api/auth/ensure-referral-code/
    If the logged-in user has no referral code (e.g. created via Django admin),
    generate one now. Callable by the user themselves.
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        user = request.user
        if user.referral_code:
            return Response({'detail': 'Already has referral code.', 'referral_code': user.referral_code})

        if user.role == 'beneficiary':
            return Response({'detail': 'Beneficiaries do not get referral codes.'}, status=status.HTTP_400_BAD_REQUEST)

        if not user.area and user.role not in ('admin', 'super_admin'):
            return Response({'detail': 'Cannot generate referral code without an area assigned.'}, status=status.HTTP_400_BAD_REQUEST)

        from django.utils import timezone
        from django.db import transaction

        with transaction.atomic():
            if user.area:
                from referrals.utils import generate_referral_code
                referral_code, referral_token = generate_referral_code(user.role, user.area)
            else:
                today = timezone.localdate()
                date_str = today.strftime('%Y_%m_%d')
                count = User.objects.filter(role=user.role, referral_code__isnull=False).count()
                prefix = {'admin': 'A', 'super_admin': 'SA'}.get(user.role, 'X')
                referral_code = f"{date_str}_{prefix}{count + 1:02d}"

            user.referral_code = referral_code
            if user.area:
                user.referral_token = referral_token
            else:
                from referrals.token_utils import generate_referral_token
                user.referral_token = generate_referral_token()
            user.save(update_fields=['referral_code', 'referral_token'])

        return Response({'detail': 'Referral code generated.', 'referral_code': referral_code})