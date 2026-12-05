from django.urls import path
from .views import (
    CategoryListCreateView, CategoryDetailView,
    ServiceListCreateView, ServiceDetailView,
    ApplicationStepListCreateView, ApplicationStepDetailView,
    RequiredDocumentListCreateView, RequiredDocumentDetailView,
    ApplicationListView, ApplicationCreateView, ApplicationDetailView,
    ApplicationUpdateView, ApplicationSubmitView,
    ApplicationDocumentUploadView, ApplicationDocumentVerifyView,
    ApplicationSignatureView,
    ApplicationPaymentUploadView, ApplicationPaymentVerifyView,
    ApplicationAssignView, ApplicationStatusUpdateView,
    ApplicationRequestDocumentsView, ApplicationRejectView, ApplicationApproveView,
    ApplicationCompleteView, ApplicationTimelineView, ApplicationDownloadView,
    SecureFileDownloadView, DashboardStatsView,
)

urlpatterns = [
    # Catalog
    path('categories/', CategoryListCreateView.as_view(), name='esevai-category-list'),
    path('categories/<int:pk>/', CategoryDetailView.as_view(), name='esevai-category-detail'),
    path('services/', ServiceListCreateView.as_view(), name='esevai-service-list'),
    path('services/<int:pk>/', ServiceDetailView.as_view(), name='esevai-service-detail'),
    path('services/<int:service_pk>/steps/', ApplicationStepListCreateView.as_view(), name='esevai-step-list'),
    path('steps/<int:pk>/', ApplicationStepDetailView.as_view(), name='esevai-step-detail'),
    path('services/<int:service_pk>/documents/', RequiredDocumentListCreateView.as_view(), name='esevai-required-doc-list'),
    path('documents/<int:pk>/', RequiredDocumentDetailView.as_view(), name='esevai-required-doc-detail'),

    # Applications
    path('applications/', ApplicationListView.as_view(), name='esevai-application-list'),
    path('applications/create/', ApplicationCreateView.as_view(), name='esevai-application-create'),
    path('applications/<int:pk>/', ApplicationDetailView.as_view(), name='esevai-application-detail'),
    path('applications/<int:pk>/update/', ApplicationUpdateView.as_view(), name='esevai-application-update'),
    path('applications/<int:pk>/submit/', ApplicationSubmitView.as_view(), name='esevai-application-submit'),
    path('applications/<int:pk>/timeline/', ApplicationTimelineView.as_view(), name='esevai-application-timeline'),
    path('applications/<int:pk>/download/', ApplicationDownloadView.as_view(), name='esevai-application-download'),

    # Documents
    path('applications/<int:pk>/documents/<int:doc_id>/upload/', ApplicationDocumentUploadView.as_view(), name='esevai-doc-upload'),
    path('applications/<int:pk>/documents/<int:doc_id>/verify/', ApplicationDocumentVerifyView.as_view(), name='esevai-doc-verify'),

    # Signature
    path('applications/<int:pk>/signature/', ApplicationSignatureView.as_view(), name='esevai-signature'),

    # Payment
    path('applications/<int:pk>/payment/', ApplicationPaymentUploadView.as_view(), name='esevai-payment-upload'),
    path('applications/<int:pk>/payment/verify/', ApplicationPaymentVerifyView.as_view(), name='esevai-payment-verify'),

    # Workflow actions
    path('applications/<int:pk>/assign/', ApplicationAssignView.as_view(), name='esevai-application-assign'),
    path('applications/<int:pk>/status/', ApplicationStatusUpdateView.as_view(), name='esevai-application-status'),
    path('applications/<int:pk>/request-documents/', ApplicationRequestDocumentsView.as_view(), name='esevai-application-request-docs'),
    path('applications/<int:pk>/reject/', ApplicationRejectView.as_view(), name='esevai-application-reject'),
    path('applications/<int:pk>/approve/', ApplicationApproveView.as_view(), name='esevai-application-approve'),
    path('applications/<int:pk>/complete/', ApplicationCompleteView.as_view(), name='esevai-application-complete'),

    # Secure file access
    path('files/<str:kind>/<int:object_id>/', SecureFileDownloadView.as_view(), name='esevai-file-download'),

    # Admin dashboard
    path('stats/', DashboardStatsView.as_view(), name='esevai-stats'),
]
