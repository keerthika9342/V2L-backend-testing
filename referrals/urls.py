from django.urls import path
from .views import (
    ValidateReferralLinkView, ReferralRegisterView,
    ReferralRequestListView, ReferralApproveView, ReferralRejectView,
    MyReferralLinkView, ReferralTreeView,
    NavbarPermissionListView, NavbarPermissionDetailView, MyNavbarPermissionsView,
)

urlpatterns = [
    path('validate/', ValidateReferralLinkView.as_view(), name='validate-referral'),
    path('register/', ReferralRegisterView.as_view(), name='referral-register'),
    path('requests/', ReferralRequestListView.as_view(), name='referral-requests'),
    path('requests/<int:pk>/approve/', ReferralApproveView.as_view(), name='referral-approve'),
    path('requests/<int:pk>/reject/', ReferralRejectView.as_view(), name='referral-reject'),
    path('my-link/', MyReferralLinkView.as_view(), name='my-referral-link'),
    path('tree/', ReferralTreeView.as_view(), name='referral-tree-self'),
    path('tree/<int:pk>/', ReferralTreeView.as_view(), name='referral-tree'),
    path('navbar-permissions/', NavbarPermissionListView.as_view(), name='navbar-permissions'),
    path('navbar-permissions/<int:pk>/', NavbarPermissionDetailView.as_view(), name='navbar-permission-detail'),
    path('navbar-permissions/me/', MyNavbarPermissionsView.as_view(), name='my-navbar-permissions'),
]
