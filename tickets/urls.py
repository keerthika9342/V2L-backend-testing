from django.urls import path
from .views import (
    TicketListView, TicketDetailView, TicketCreateView,
    TicketRejectView,
    MemberRequestTicketView, BeneficiarySelectMemberView, ClaimTicketView,
    SubmitResolutionView, ApproveResolutionView,
    ExtensionRequestView, ExtensionResponseView,
    WithdrawalRequestView, WithdrawalResponseView, WithdrawGeneralTicketView,
    TicketMemberRequestsListView,
)

urlpatterns = [
    path('', TicketListView.as_view(), name='ticket-list'),
    path('create/', TicketCreateView.as_view(), name='ticket-create'),
    path('<int:pk>/', TicketDetailView.as_view(), name='ticket-detail'),
    path('<int:pk>/reject/', TicketRejectView.as_view(), name='ticket-reject'),
    path('<int:pk>/request/', MemberRequestTicketView.as_view(), name='ticket-member-request'),
    path('<int:pk>/select-member/', BeneficiarySelectMemberView.as_view(), name='ticket-select-member'),
    path('<int:pk>/claim/', ClaimTicketView.as_view(), name='ticket-claim'),
    path('<int:pk>/withdraw-general/', WithdrawGeneralTicketView.as_view(), name='ticket-withdraw-general'),
    path('<int:pk>/resolve/', SubmitResolutionView.as_view(), name='ticket-resolve'),
    path('<int:pk>/approve-resolution/', ApproveResolutionView.as_view(), name='ticket-approve-resolution'),
    path('<int:pk>/request-extension/', ExtensionRequestView.as_view(), name='ticket-extension-request'),
    path('<int:pk>/withdraw/', WithdrawalRequestView.as_view(), name='ticket-withdrawal-request'),
    path('<int:pk>/member-requests/', TicketMemberRequestsListView.as_view(), name='ticket-member-requests'),
    path('extension/<int:pk>/respond/', ExtensionResponseView.as_view(), name='extension-respond'),
    path('withdrawal/<int:pk>/respond/', WithdrawalResponseView.as_view(), name='withdrawal-respond'),
]