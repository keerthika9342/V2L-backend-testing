from django.urls import path
from .views import (
    LeaderLevelListCreateView, LeaderLevelDetailView,
    LeaderLevelPermissionUpdateView, ApprovalChainView,
    LeaderProfileListView, MyLeaderProfileView,
    PromotionCheckView, PromotionRequestCreateView,
    PromotionRequestListView, PromotionApproveView, PromotionRejectView,
    TicketProgressListCreateView, MyLevelPermissionsView,
)

urlpatterns = [
    # Leader levels (admin CRUD)
    path('levels/', LeaderLevelListCreateView.as_view(), name='leader-levels'),
    path('levels/<int:pk>/', LeaderLevelDetailView.as_view(), name='leader-level-detail'),
    path('levels/<int:level_id>/permissions/', LeaderLevelPermissionUpdateView.as_view(), name='level-permissions'),
    path('approval-chain/', ApprovalChainView.as_view(), name='approval-chain'),

    # Leader profiles
    path('leaders/', LeaderProfileListView.as_view(), name='leader-profiles'),
    path('my-profile/', MyLeaderProfileView.as_view(), name='my-leader-profile'),
    path('my-permissions/', MyLevelPermissionsView.as_view(), name='my-level-permissions'),

    # Promotion system
    path('promotion/check/', PromotionCheckView.as_view(), name='promotion-check'),
    path('promotion/request/', PromotionRequestCreateView.as_view(), name='promotion-request'),
    path('promotion/requests/', PromotionRequestListView.as_view(), name='promotion-list'),
    path('promotion/<int:pk>/approve/', PromotionApproveView.as_view(), name='promotion-approve'),
    path('promotion/<int:pk>/reject/', PromotionRejectView.as_view(), name='promotion-reject'),

    # Ticket progress updates
    path('tickets/<int:ticket_id>/progress/', TicketProgressListCreateView.as_view(), name='ticket-progress'),
]