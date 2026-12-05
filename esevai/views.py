from rest_framework import generics, status, views
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from django.utils import timezone
from django.db import transaction
from django.http import FileResponse, Http404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter

from accounts.permissions import IsAdmin, IsAdminOrMember
from notifications.models import Notification
from notifications.utils import safe_notify

from .models import (
    ESevaiCategory, ESevaiService, ESevaiRequiredDocument, ESevaiApplicationStep,
    ESevaiApplication, ESevaiApplicationDocument, ESevaiPayment,
    ESevaiDigitalSignature, ESevaiApplicationTimeline,
)
from .serializers import (
    ESevaiCategorySerializer, ESevaiRequiredDocumentSerializer, ESevaiApplicationStepSerializer,
    ESevaiServiceListSerializer, ESevaiServiceDetailSerializer,
    ESevaiApplicationListSerializer, ESevaiApplicationDetailSerializer,
    ESevaiApplicationCreateSerializer, ESevaiApplicationDocumentSerializer,
    ESevaiPaymentSerializer, ESevaiDigitalSignatureSerializer,
    ESevaiTimelineSerializer, ESevaiRejectSerializer, ESevaiStatusUpdateSerializer,
    ESevaiAssignSerializer, ESevaiRequestDocumentsSerializer,
    ESevaiDocumentVerifySerializer, ESevaiPaymentVerifySerializer,
    ESevaiCompleteSerializer,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def notify(recipient, n_type, title, message, application=None):
    safe_notify(
        recipient=recipient, notification_type=n_type,
        title=title, message=message, esevai_application=application,
    )


def add_timeline(application, action, performed_by=None, remarks=''):
    ESevaiApplicationTimeline.objects.create(
        application=application,
        action=action,
        status_at_time=application.status,
        remarks=remarks,
        performed_by=performed_by,
    )


def validate_image_file(uploaded_file):
    """Returns an error string if the file isn't a genuine, openable image."""
    from django.core.exceptions import ValidationError
    from core.validators import validate_upload
    try:
        validate_upload(uploaded_file, {'jpg', 'jpeg', 'png', 'webp'})
    except ValidationError as exc:
        return str(exc.message)
    return None


def user_can_access_application(user, application):
    if user.role in ('admin', 'super_admin'):
        return True
    if application.applicant_id == user.id:
        return True
    if user.role == 'member' and application.assigned_member_id == user.id:
        return True
    return False


def get_accessible_application_or_404(user, pk):
    try:
        application = ESevaiApplication.objects.select_related(
            'service__category', 'applicant', 'assigned_member'
        ).get(pk=pk)
    except ESevaiApplication.DoesNotExist:
        raise Http404('Application not found.')
    if not user_can_access_application(user, application):
        return None
    return application


# ── Categories ────────────────────────────────────────────────────────────────

class CategoryListCreateView(generics.ListCreateAPIView):
    serializer_class = ESevaiCategorySerializer

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_queryset(self):
        qs = ESevaiCategory.objects.all()
        if self.request.query_params.get('active_only'):
            qs = qs.filter(is_active=True)
        return qs


class CategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ESevaiCategorySerializer
    queryset = ESevaiCategory.objects.all()

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


# ── Services ──────────────────────────────────────────────────────────────────

class ServiceListCreateView(generics.ListCreateAPIView):
    pagination_class = None
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ('category', 'is_active', 'payment_required')
    search_fields = ('name', 'description', 'short_description')
    ordering_fields = ('name', 'created_at', 'service_fee')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return ESevaiServiceDetailSerializer
        return ESevaiServiceListSerializer

    def get_queryset(self):
        qs = ESevaiService.objects.select_related('category')
        if self.request.query_params.get('active_only'):
            qs = qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class ServiceDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ESevaiServiceDetailSerializer
    queryset = ESevaiService.objects.select_related('category').prefetch_related('required_documents')
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


class ApplicationStepListCreateView(generics.ListCreateAPIView):
    serializer_class = ESevaiApplicationStepSerializer
    permission_classes = (IsAuthenticated, IsAdmin)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get_queryset(self):
        return ESevaiApplicationStep.objects.filter(service_id=self.kwargs['service_pk'])

    def perform_create(self, serializer):
        serializer.save(service_id=self.kwargs['service_pk'])


class ApplicationStepDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ESevaiApplicationStepSerializer
    queryset = ESevaiApplicationStep.objects.all()
    permission_classes = (IsAuthenticated, IsAdmin)
    parser_classes = (MultiPartParser, FormParser, JSONParser)


# ── Required documents (admin-managed, dynamic per service) ─────────────────

class RequiredDocumentListCreateView(generics.ListCreateAPIView):
    serializer_class = ESevaiRequiredDocumentSerializer
    permission_classes = (IsAuthenticated, IsAdmin)

    def get_queryset(self):
        return ESevaiRequiredDocument.objects.filter(service_id=self.kwargs['service_pk'])

    def perform_create(self, serializer):
        serializer.save(service_id=self.kwargs['service_pk'])


class RequiredDocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ESevaiRequiredDocumentSerializer
    queryset = ESevaiRequiredDocument.objects.all()
    permission_classes = (IsAuthenticated, IsAdmin)


# ── Applications ──────────────────────────────────────────────────────────────

class ApplicationListView(generics.ListAPIView):
    """
    - Admin/SuperAdmin: all applications
    - Member: applications assigned to them
    - Beneficiary/other roles: only their own applications
    Supports ?status=, ?service=, ?payment_status=, ?assigned_member=, and search.
    """
    serializer_class = ESevaiApplicationListSerializer
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ('status', 'payment_status', 'service', 'assigned_member')
    search_fields = ('application_number', 'applicant_name', 'beneficiary_name')
    ordering_fields = ('created_at', 'submitted_at', 'updated_at')
    ordering = ('-created_at',)

    def get_queryset(self):
        user = self.request.user
        qs = ESevaiApplication.objects.select_related(
            'service__category', 'applicant', 'assigned_member'
        )
        if user.role in ('admin', 'super_admin'):
            return qs
        if user.role == 'member':
            return qs.filter(assigned_member=user)
        return qs.filter(applicant=user)


class ApplicationCreateView(views.APIView):
    """POST /api/esevai/applications/create/ — creates a Draft application."""
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = ESevaiApplicationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        data = serializer.validated_data
        service = data['service']

        with transaction.atomic():
            application = ESevaiApplication.objects.create(
                application_number=f"DRAFT-{timezone.now().strftime('%Y%m%d%H%M%S%f')}",
                service=service,
                applicant=user,
                applicant_name=data.get('applicant_name') or user.full_name,
                applicant_mobile=data.get('applicant_mobile') or user.mobile,
                applicant_email=data.get('applicant_email') or user.email,
                applicant_address=data.get('applicant_address') or user.address,
                beneficiary_name=data.get('beneficiary_name') or user.full_name,
                beneficiary_mobile=data.get('beneficiary_mobile') or user.mobile,
                beneficiary_relation=data.get('beneficiary_relation') or 'Self',
                status=ESevaiApplication.STATUS_DRAFT,
                payment_status=(
                    ESevaiApplication.PAYMENT_PENDING if service.payment_required
                    else ESevaiApplication.PAYMENT_NOT_REQUIRED
                ),
            )

            # Create one document row per required-document definition
            for req_doc in service.required_documents.all():
                ESevaiApplicationDocument.objects.create(
                    application=application,
                    required_document=req_doc,
                    document_name=req_doc.document_name,
                    is_required=req_doc.is_required,
                )

            if service.payment_required:
                ESevaiPayment.objects.create(
                    application=application,
                    amount=service.service_fee,
                    payment_status=ESevaiPayment.STATUS_PENDING,
                )

            add_timeline(application, 'Application draft created', performed_by=user)

        detail = ESevaiApplicationDetailSerializer(application, context={'request': request})
        return Response(detail.data, status=status.HTTP_201_CREATED)


class ApplicationDetailView(views.APIView):
    """GET /api/esevai/applications/<pk>/"""
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        serializer = ESevaiApplicationDetailSerializer(application, context={'request': request})
        return Response(serializer.data)

    def delete(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if application.applicant_id != request.user.id:
            return Response({'detail': 'Only the applicant can delete this application.'}, status=status.HTTP_403_FORBIDDEN)
        if application.status != ESevaiApplication.STATUS_DRAFT:
            return Response({'detail': 'Only draft applications can be deleted.'}, status=status.HTTP_400_BAD_REQUEST)

        application.delete()
        return Response({'detail': 'Application deleted.'}, status=status.HTTP_200_OK)


class ApplicationUpdateView(views.APIView):
    """PATCH /api/esevai/applications/<pk>/update/ — edit a Draft application's
    applicant/beneficiary details before submission."""
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def patch(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if not application.is_editable():
            return Response({'detail': 'Only draft applications can be edited.'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ESevaiApplicationCreateSerializer(application, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        for field in (
            'applicant_name', 'applicant_mobile', 'applicant_email', 'applicant_address',
            'beneficiary_name', 'beneficiary_mobile', 'beneficiary_relation',
        ):
            if field in serializer.validated_data:
                setattr(application, field, serializer.validated_data[field])
        application.save()
        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationSubmitView(views.APIView):
    """
    POST /api/esevai/applications/<pk>/submit/
    Enforces all business rules before final submission:
      - all required documents uploaded
      - digital signature present
      - payment screenshot uploaded (if the service requires payment)
    """
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if application.applicant_id != request.user.id:
            return Response({'detail': 'Only the applicant can submit this application.'}, status=status.HTTP_403_FORBIDDEN)
        if application.status != ESevaiApplication.STATUS_DRAFT:
            return Response({'detail': 'This application has already been submitted.'}, status=status.HTTP_400_BAD_REQUEST)

        missing = []
        if not application.mandatory_documents_complete():
            missing.append('All required documents must be uploaded.')
        if not application.has_signature():
            missing.append('A digital signature is required.')
        if not application.payment_ready_for_submission():
            missing.append('Payment screenshot must be uploaded before submission.')

        if missing:
            return Response({'detail': 'Application incomplete.', 'errors': missing}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            application.application_number = ESevaiApplication.generate_application_number()
            application.submitted_at = timezone.now()
            if application.service.payment_required:
                application.status = ESevaiApplication.STATUS_PAYMENT_VERIFICATION
                application.payment_status = ESevaiPayment.STATUS_SCREENSHOT_UPLOADED
            else:
                application.status = ESevaiApplication.STATUS_UNDER_REVIEW
            application.save()

            add_timeline(application, 'Application submitted', performed_by=request.user)

        for admin in _admin_users():
            notify(
                admin, Notification.TYPE_ESEVAI_SUBMITTED,
                'New E-Sevai application',
                f'{application.applicant.full_name} submitted "{application.service.name}" '
                f'({application.application_number}).',
                application,
            )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


def _admin_users():
    from accounts.models import User
    return User.objects.filter(role__in=('admin', 'super_admin'), is_active=True)


# ── Documents ─────────────────────────────────────────────────────────────────

class ApplicationDocumentUploadView(views.APIView):
    """POST /api/esevai/applications/<pk>/documents/<doc_id>/upload/"""
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, pk, doc_id):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if application.applicant_id != request.user.id:
            return Response({'detail': 'Only the applicant can upload documents.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            doc = application.documents.get(pk=doc_id)
        except ESevaiApplicationDocument.DoesNotExist:
            return Response({'detail': 'Document requirement not found.'}, status=status.HTTP_404_NOT_FOUND)

        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({'detail': 'No file provided.'}, status=status.HTTP_400_BAD_REQUEST)

        if doc.required_document:
            ext = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
            allowed = doc.required_document.allowed_extensions()
            if allowed and ext not in allowed:
                return Response(
                    {'detail': f"Invalid file type. Allowed types: {', '.join(allowed)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            max_bytes = doc.required_document.max_file_size_mb * 1024 * 1024
            if uploaded_file.size > max_bytes:
                return Response(
                    {'detail': f"File too large. Maximum size is {doc.required_document.max_file_size_mb}MB."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        from django.core.exceptions import ValidationError
        from core.validators import validate_upload
        try:
            validate_upload(uploaded_file)
        except ValidationError as exc:
            return Response({'detail': str(exc.message)}, status=status.HTTP_400_BAD_REQUEST)

        doc.uploaded_file = uploaded_file
        doc.verification_status = ESevaiApplicationDocument.VERIFICATION_UPLOADED
        doc.rejection_reason = ''
        doc.uploaded_by = request.user
        doc.uploaded_at = timezone.now()
        doc.verified_by = None
        doc.verified_at = None
        doc.save()

        add_timeline(
            application, f'Document "{doc.document_name}" uploaded',
            performed_by=request.user,
        )

        if application.assigned_member:
            notify(
                application.assigned_member, Notification.TYPE_ESEVAI_DOCUMENT_UPLOADED,
                'Document uploaded',
                f'"{doc.document_name}" was uploaded for {application.application_number}.',
                application,
            )

        return Response(ESevaiApplicationDocumentSerializer(doc, context={'request': request}).data)


class ApplicationDocumentVerifyView(views.APIView):
    """POST /api/esevai/applications/<pk>/documents/<doc_id>/verify/"""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk, doc_id):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            doc = application.documents.get(pk=doc_id)
        except ESevaiApplicationDocument.DoesNotExist:
            return Response({'detail': 'Document not found.'}, status=status.HTTP_404_NOT_FOUND)

        serializer = ESevaiDocumentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        doc.verification_status = data['verification_status']
        doc.rejection_reason = data.get('rejection_reason', '')
        doc.verified_by = request.user
        doc.verified_at = timezone.now()
        doc.save()

        label = dict(ESevaiApplicationDocument.VERIFICATION_CHOICES)[data['verification_status']]
        add_timeline(
            application, f'Document "{doc.document_name}" — {label}',
            performed_by=request.user, remarks=data.get('rejection_reason', ''),
        )

        if data['verification_status'] != ESevaiApplicationDocument.VERIFICATION_VERIFIED:
            notify(
                application.applicant, Notification.TYPE_ESEVAI_DOCUMENT_REJECTED,
                'Document needs attention',
                f'"{doc.document_name}" for {application.application_number}: {label}. '
                f'{data.get("rejection_reason", "")}',
                application,
            )

        return Response(ESevaiApplicationDocumentSerializer(doc, context={'request': request}).data)


# ── Digital signature ──────────────────────────────────────────────────────

class ApplicationSignatureView(views.APIView):
    """POST /api/esevai/applications/<pk>/signature/"""
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if application.applicant_id != request.user.id:
            return Response({'detail': 'Only the applicant can sign this application.'}, status=status.HTTP_403_FORBIDDEN)

        image = request.FILES.get('signature_image')
        if not image:
            return Response({'detail': 'No signature image provided.'}, status=status.HTTP_400_BAD_REQUEST)
        err = validate_image_file(image)
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)

        signature, _ = ESevaiDigitalSignature.objects.update_or_create(
            application=application, defaults={'signature_image': image}
        )
        add_timeline(application, 'Digital signature captured', performed_by=request.user)
        return Response(ESevaiDigitalSignatureSerializer(signature, context={'request': request}).data)

    def get(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        try:
            signature = application.signature
        except ESevaiDigitalSignature.DoesNotExist:
            return Response({'detail': 'No signature yet.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(ESevaiDigitalSignatureSerializer(signature, context={'request': request}).data)


# ── Payment ───────────────────────────────────────────────────────────────────

class ApplicationPaymentUploadView(views.APIView):
    """POST /api/esevai/applications/<pk>/payment/ — upload/replace screenshot."""
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if application.applicant_id != request.user.id:
            return Response({'detail': 'Only the applicant can upload payment proof.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            payment = application.payment
        except ESevaiPayment.DoesNotExist:
            return Response({'detail': 'This service does not require payment.'}, status=status.HTTP_400_BAD_REQUEST)

        screenshot = request.FILES.get('payment_screenshot')
        if not screenshot:
            return Response({'detail': 'No screenshot provided.'}, status=status.HTTP_400_BAD_REQUEST)
        err = validate_image_file(screenshot)
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)

        # Uploading a screenshot never auto-verifies payment — it only marks
        # it ready for Admin/Member review.
        payment.payment_screenshot = screenshot
        payment.payment_status = ESevaiPayment.STATUS_SCREENSHOT_UPLOADED
        payment.uploaded_at = timezone.now()
        payment.verified_by = None
        payment.verified_at = None
        payment.verification_remark = ''
        payment.save()

        if application.status != ESevaiApplication.STATUS_DRAFT:
            application.payment_status = ESevaiApplication.PAYMENT_SCREENSHOT_UPLOADED
            application.save(update_fields=['payment_status'])

        add_timeline(application, 'Payment screenshot uploaded', performed_by=request.user)

        for admin in _admin_users():
            notify(
                admin, Notification.TYPE_ESEVAI_PAYMENT_UPLOADED,
                'Payment screenshot uploaded',
                f'{application.applicant.full_name} uploaded payment proof for {application.application_number}.',
                application,
            )

        return Response(ESevaiPaymentSerializer(payment, context={'request': request}).data)


class ApplicationPaymentVerifyView(views.APIView):
    """POST /api/esevai/applications/<pk>/payment/verify/"""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            payment = application.payment
        except ESevaiPayment.DoesNotExist:
            return Response({'detail': 'This application has no payment record.'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ESevaiPaymentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        payment.payment_status = data['payment_status']
        payment.verification_remark = data.get('verification_remark', '')
        payment.verified_by = request.user
        payment.verified_at = timezone.now()
        payment.save()

        application.payment_status = data['payment_status']
        if data['payment_status'] == ESevaiPayment.STATUS_VERIFIED and application.status == ESevaiApplication.STATUS_PAYMENT_VERIFICATION:
            application.status = ESevaiApplication.STATUS_UNDER_REVIEW
        application.save()

        verb = 'verified' if data['payment_status'] == ESevaiPayment.STATUS_VERIFIED else 'rejected'
        add_timeline(
            application, f'Payment {verb}', performed_by=request.user,
            remarks=data.get('verification_remark', ''),
        )
        notify(
            application.applicant,
            Notification.TYPE_ESEVAI_PAYMENT_VERIFIED if verb == 'verified' else Notification.TYPE_ESEVAI_PAYMENT_REJECTED,
            f'Payment {verb}',
            f'Your payment for {application.application_number} was {verb}. {data.get("verification_remark", "")}',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


# ── Admin/Member processing workflow ─────────────────────────────────────────

class ApplicationAssignView(views.APIView):
    """POST /api/esevai/applications/<pk>/assign/"""
    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, pk):
        try:
            application = ESevaiApplication.objects.select_related('applicant').get(pk=pk)
        except ESevaiApplication.DoesNotExist:
            return Response({'detail': 'Application not found.'}, status=status.HTTP_404_NOT_FOUND)

        serializer = ESevaiAssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from accounts.models import User
        try:
            member = User.objects.get(pk=serializer.validated_data['member_id'], role='member')
        except User.DoesNotExist:
            return Response({'detail': 'Member not found.'}, status=status.HTTP_404_NOT_FOUND)

        application.assigned_member = member
        application.assigned_at = timezone.now()
        if application.status in (
            ESevaiApplication.STATUS_UNDER_REVIEW, ESevaiApplication.STATUS_SUBMITTED,
        ):
            application.status = ESevaiApplication.STATUS_ASSIGNED
        application.save()

        add_timeline(
            application, f'Assigned to {member.full_name}', performed_by=request.user,
        )
        notify(
            member, Notification.TYPE_ESEVAI_ASSIGNED,
            'New E-Sevai application assigned',
            f'{application.application_number} ({application.service.name}) has been assigned to you.',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationStatusUpdateView(views.APIView):
    """POST /api/esevai/applications/<pk>/status/ — generic status change."""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = ESevaiStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        application.status = data['status']
        if data.get('remarks'):
            application.member_remarks = data['remarks']
        if data['status'] == ESevaiApplication.STATUS_COMPLETED:
            application.completed_at = timezone.now()
        application.save()

        add_timeline(
            application, f'Status changed to {application.get_status_display()}',
            performed_by=request.user, remarks=data.get('remarks', ''),
        )
        notify(
            application.applicant, Notification.TYPE_ESEVAI_STATUS_CHANGED,
            'Application status updated',
            f'{application.application_number} status is now "{application.get_status_display()}".',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationRequestDocumentsView(views.APIView):
    """POST /api/esevai/applications/<pk>/request-documents/"""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = ESevaiRequestDocumentsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = serializer.validated_data['note']

        application.additional_documents_note = note
        application.status = ESevaiApplication.STATUS_DOCUMENTS_REQUIRED
        application.save()

        add_timeline(application, 'Additional documents requested', performed_by=request.user, remarks=note)
        notify(
            application.applicant, Notification.TYPE_ESEVAI_DOCUMENTS_REQUESTED,
            'Additional documents required',
            f'{application.application_number}: {note}',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationRejectView(views.APIView):
    """POST /api/esevai/applications/<pk>/reject/"""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = ESevaiRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reason = serializer.validated_data['rejection_reason']

        application.status = ESevaiApplication.STATUS_REJECTED
        application.rejection_reason = reason
        application.save()

        add_timeline(application, 'Application rejected', performed_by=request.user, remarks=reason)
        notify(
            application.applicant, Notification.TYPE_ESEVAI_REJECTED,
            'Application rejected',
            f'{application.application_number} was rejected. Reason: {reason}',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationApproveView(views.APIView):
    """POST /api/esevai/applications/<pk>/approve/"""
    permission_classes = (IsAuthenticated, IsAdminOrMember)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        application.status = ESevaiApplication.STATUS_APPROVED
        application.save()

        add_timeline(application, 'Application approved', performed_by=request.user)
        notify(
            application.applicant, Notification.TYPE_ESEVAI_APPROVED,
            'Application approved',
            f'{application.application_number} has been approved and is now being processed.',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationCompleteView(views.APIView):
    """POST /api/esevai/applications/<pk>/complete/ — Member marks completed,
    optionally uploading the final government-issued document."""
    permission_classes = (IsAuthenticated, IsAdminOrMember)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def post(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        serializer = ESevaiCompleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        application.status = ESevaiApplication.STATUS_COMPLETED
        application.completed_at = timezone.now()
        if serializer.validated_data.get('remarks'):
            application.member_remarks = serializer.validated_data['remarks']
        if serializer.validated_data.get('final_document'):
            application.final_document = serializer.validated_data['final_document']
        application.save()

        add_timeline(
            application, 'Application completed', performed_by=request.user,
            remarks=serializer.validated_data.get('remarks', ''),
        )
        notify(
            application.applicant, Notification.TYPE_ESEVAI_COMPLETED,
            'Application completed',
            f'{application.application_number} is complete. '
            f'{"Your final document is ready to download." if application.final_document else ""}',
            application,
        )

        return Response(ESevaiApplicationDetailSerializer(application, context={'request': request}).data)


class ApplicationTimelineView(generics.ListAPIView):
    """GET /api/esevai/applications/<pk>/timeline/"""
    serializer_class = ESevaiTimelineSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        application = get_accessible_application_or_404(self.request.user, self.kwargs['pk'])
        if application is None:
            return ESevaiApplicationTimeline.objects.none()
        return application.timeline.select_related('performed_by')


# ── Secure file access ────────────────────────────────────────────────────────

class SecureFileDownloadView(views.APIView):
    """
    GET /api/esevai/files/<kind>/<object_id>/
        ?download_format=original|pdf|png|jpg
        &quality=1-100          (compression/quality for pdf/png/jpg targets)
        &width=<px>&height=<px> (resize target, png/jpg targets only)
        &preview=1              (return {"estimated_size_bytes": N} instead of the file)
    kind ∈ document | payment | signature | final_document
    Streams the file only if the requesting user is permitted to see it.
    Always forces a real "Save As" download (Content-Disposition: attachment)
    unless preview=1, which just reports the size the resulting file would be
    (used to drive a live size estimate next to a quality/size slider without
    actually triggering a download on every slider move).
    """
    permission_classes = (IsAuthenticated,)

    def get(self, request, kind, object_id):
        user = request.user
        file_field = None
        application = None

        if kind == 'document':
            try:
                doc = ESevaiApplicationDocument.objects.select_related('application').get(pk=object_id)
            except ESevaiApplicationDocument.DoesNotExist:
                raise Http404
            application = doc.application
            file_field = doc.uploaded_file
        elif kind == 'payment':
            try:
                payment = ESevaiPayment.objects.select_related('application').get(pk=object_id)
            except ESevaiPayment.DoesNotExist:
                raise Http404
            application = payment.application
            file_field = payment.payment_screenshot
        elif kind == 'signature':
            try:
                sig = ESevaiDigitalSignature.objects.select_related('application').get(pk=object_id)
            except ESevaiDigitalSignature.DoesNotExist:
                raise Http404
            application = sig.application
            file_field = sig.signature_image
        elif kind == 'final_document':
            try:
                application = ESevaiApplication.objects.get(pk=object_id)
            except ESevaiApplication.DoesNotExist:
                raise Http404
            file_field = application.final_document
        else:
            raise Http404

        if not user_can_access_application(user, application):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        if not file_field:
            raise Http404('File not found.')

        original_name = file_field.name.rsplit('/', 1)[-1]
        download_format = request.query_params.get('download_format', 'original')
        is_already_pdf = original_name.lower().endswith('.pdf')
        is_preview = request.query_params.get('preview') == '1'

        quality = request.query_params.get('quality')
        width = request.query_params.get('width')
        height = request.query_params.get('height')
        try:
            quality = int(quality) if quality is not None else 90
            width = int(width) if width else None
            height = int(height) if height else None
        except ValueError:
            return Response(
                {'detail': 'Quality, width, and height must be whole numbers.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= quality <= 100:
            return Response({'detail': 'Quality must be between 1 and 100.'}, status=status.HTTP_400_BAD_REQUEST)
        if bool(width) != bool(height) or (
            width is not None and (
                width < 1 or height < 1 or width > 4000 or height > 4000 or width * height > 16_000_000
            )
        ):
            return Response(
                {'detail': 'Provide both dimensions, each at most 4000 pixels and 16 megapixels total.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        def respond(buffer, filename, content_type):
            if is_preview:
                size = len(buffer.getbuffer())
                return Response({'estimated_size_bytes': size})
            resp = FileResponse(buffer, as_attachment=True, filename=filename)
            return resp

        # Image source → PDF (with adjustable compression quality)
        if download_format == 'pdf' and not is_already_pdf:
            try:
                from PIL import Image as PILImage, UnidentifiedImageError
                with file_field.open('rb') as fh:
                    PILImage.open(fh).verify()
            except (UnidentifiedImageError, OSError, ValueError):
                return Response(
                    {'detail': 'This file cannot be converted to PDF (not a recognised image).'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                from .pdf import image_file_to_pdf
            except ImportError:
                return Response(
                    {'detail': "PDF conversion is unavailable on the server: the 'reportlab' "
                               "package is not installed. Run `pip install -r requirements.txt` "
                               "in the backend's virtual environment and restart the server."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            pdf_buffer = image_file_to_pdf(file_field, quality=quality)
            pdf_name = original_name.rsplit('.', 1)[0] + '.pdf'
            return respond(pdf_buffer, pdf_name, 'application/pdf')

        # PDF source → recompressed PDF (quality slider only, same page count)
        if download_format == 'pdf' and is_already_pdf:
            try:
                from .pdf import compress_pdf_file
            except ImportError:
                return Response(
                    {'detail': "PDF compression is unavailable on the server: the 'pymupdf' "
                               "package is not installed. Run `pip install -r requirements.txt` "
                               "in the backend's virtual environment and restart the server."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            try:
                pdf_buffer = compress_pdf_file(file_field, quality=quality)
            except Exception:
                return Response({'detail': 'This PDF could not be compressed.'}, status=status.HTTP_400_BAD_REQUEST)
            return respond(pdf_buffer, original_name, 'application/pdf')

        # PDF source → image (render first page; resizable, quality-adjustable)
        if download_format in ('png', 'jpg') and is_already_pdf:
            try:
                from .pdf import pdf_file_to_image
            except ImportError:
                return Response(
                    {'detail': "Image conversion is unavailable on the server: the 'pymupdf' "
                               "package is not installed. Run `pip install -r requirements.txt` "
                               "in the backend's virtual environment and restart the server."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            try:
                img_buffer = pdf_file_to_image(file_field, fmt=download_format, quality=quality, width=width, height=height)
            except Exception:
                return Response(
                    {'detail': 'This PDF could not be converted to an image.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            ext = 'jpg' if download_format == 'jpg' else 'png'
            img_name = original_name.rsplit('.', 1)[0] + f'.{ext}'
            return respond(img_buffer, img_name, f'image/{ext}')

        # Image source → resized/recompressed image (same or different format)
        if download_format in ('png', 'jpg') and not is_already_pdf:
            try:
                from PIL import UnidentifiedImageError
                from .pdf import resize_image_file
            except ImportError:
                return Response(
                    {'detail': "Image processing is unavailable on the server. Run "
                               "`pip install -r requirements.txt` and restart the server."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            try:
                img_buffer = resize_image_file(file_field, fmt=download_format, quality=quality, width=width, height=height)
            except UnidentifiedImageError:
                return Response(
                    {'detail': 'This file is not a recognised image.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            ext = 'jpg' if download_format == 'jpg' else 'png'
            img_name = original_name.rsplit('.', 1)[0] + f'.{ext}'
            return respond(img_buffer, img_name, f'image/{ext}')

        if is_preview:
            try:
                size = file_field.size
            except (ValueError, OSError):
                size = None
            return Response({'estimated_size_bytes': size})
        return FileResponse(file_field.open('rb'), as_attachment=True, filename=original_name)


# ── Application PDF download ─────────────────────────────────────────────────

class ApplicationDownloadView(views.APIView):
    """GET /api/esevai/applications/<pk>/download/ — professional PDF summary."""
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        application = get_accessible_application_or_404(request.user, pk)
        if application is None:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            from .pdf import generate_application_pdf
        except ImportError:
            return Response(
                {'detail': "PDF generation is unavailable on the server: the 'reportlab' "
                           "package is not installed. Run `pip install -r requirements.txt` "
                           "in the backend's virtual environment and restart the server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        pdf_buffer = generate_application_pdf(application)
        response = FileResponse(
            pdf_buffer, as_attachment=True,
            filename=f'{application.application_number}.pdf',
        )
        return response


# ── Admin dashboard stats ─────────────────────────────────────────────────────

class DashboardStatsView(views.APIView):
    """GET /api/esevai/stats/ — Admin dashboard statistics."""
    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request):
        apps = ESevaiApplication.objects.all()
        data = {
            'total_services': ESevaiService.objects.count(),
            'active_services': ESevaiService.objects.filter(is_active=True).count(),
            'total_applications': apps.exclude(status=ESevaiApplication.STATUS_DRAFT).count(),
            'pending_applications': apps.filter(status=ESevaiApplication.STATUS_SUBMITTED).count(),
            'under_review_applications': apps.filter(status=ESevaiApplication.STATUS_UNDER_REVIEW).count(),
            'documents_required': apps.filter(status=ESevaiApplication.STATUS_DOCUMENTS_REQUIRED).count(),
            'assigned_applications': apps.filter(status=ESevaiApplication.STATUS_ASSIGNED).count(),
            'processing_applications': apps.filter(status=ESevaiApplication.STATUS_PROCESSING).count(),
            'approved_applications': apps.filter(status=ESevaiApplication.STATUS_APPROVED).count(),
            'rejected_applications': apps.filter(status=ESevaiApplication.STATUS_REJECTED).count(),
            'completed_applications': apps.filter(status=ESevaiApplication.STATUS_COMPLETED).count(),
            'payment_under_verification': apps.filter(payment_status=ESevaiPayment.STATUS_SCREENSHOT_UPLOADED).count(),
        }
        return Response(data)
