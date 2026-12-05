from django.urls import path
from .views import (
    LoginView, LogoutView, ProfileView, ChangePasswordView, RefreshCookieView, CsrfCookieView,
    AdminUserListView, AdminUserDetailView, AdminToggleUserActiveView,
    CreateAdminView, EnsureReferralCodeView,
)

urlpatterns = [
    path('login/', LoginView.as_view(), name='login'),
    path('csrf/', CsrfCookieView.as_view(), name='csrf'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('token/refresh/', RefreshCookieView.as_view(), name='token-refresh'),
    path('profile/', ProfileView.as_view(), name='profile'),
    path('change-password/', ChangePasswordView.as_view(), name='change-password'),
    path('ensure-referral-code/', EnsureReferralCodeView.as_view(), name='ensure-referral-code'),
    # Super Admin only
    path('admins/create/', CreateAdminView.as_view(), name='create-admin'),
    # Admin
    path('users/', AdminUserListView.as_view(), name='admin-user-list'),
    path('users/<int:pk>/', AdminUserDetailView.as_view(), name='admin-user-detail'),
    path('users/<int:pk>/toggle-active/', AdminToggleUserActiveView.as_view(), name='admin-toggle-active'),
]