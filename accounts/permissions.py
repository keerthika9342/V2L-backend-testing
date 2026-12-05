from rest_framework.permissions import BasePermission


class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'super_admin'


class IsAdmin(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role in ('admin', 'super_admin')


class IsLeader(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'leader'


class IsMember(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'member'


class IsBeneficiary(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == 'beneficiary'


class IsAdminOrLeader(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role in ('admin', 'super_admin', 'leader')


class IsLeaderOrMember(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role in ('leader', 'member')


class IsNotBeneficiary(BasePermission):
    """Any role except beneficiary can use this endpoint."""
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role != 'beneficiary'


class IsAdminOrMember(BasePermission):
    """Used by E-Sevai processing endpoints (document/payment verification, etc.)."""
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role in ('admin', 'super_admin', 'member')
