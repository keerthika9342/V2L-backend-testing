from rest_framework import serializers
from django.utils import timezone
from django.conf import settings
from pathlib import Path
from .models import (
    ESevaiCategory, ESevaiService, ESevaiRequiredDocument, ESevaiApplicationStep,
    ESevaiApplication, ESevaiApplicationDocument, ESevaiPayment,
    ESevaiDigitalSignature, ESevaiApplicationTimeline,
)
from accounts.serializers import UserLiteSerializer
from .guide_images import GUIDE_IMAGES


def _secure_file_url(kind, object_id, request):
    url = f'/api/esevai/files/{kind}/{object_id}/'
    return request.build_absolute_uri(url) if request else url


def _image_dimensions(file_field):
    """Cheaply reads an image's pixel dimensions (PIL only parses the header,
    it doesn't decode the full image) — returns (None, None) for non-images
    or unreadable files, without raising."""
    if not file_field:
        return None, None
    try:
        from PIL import Image as PILImage
        with file_field.open('rb') as fh:
            with PILImage.open(fh) as img:
                return img.width, img.height
    except Exception:
        return None, None


# ── Catalog ──────────────────────────────────────────────────────────────────

class ESevaiCategorySerializer(serializers.ModelSerializer):
    service_count = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiCategory
        fields = (
            'id', 'name', 'description', 'is_active',
            'service_count', 'created_at', 'updated_at',
        )

    def get_service_count(self, obj):
        return obj.services.count()


class ESevaiRequiredDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ESevaiRequiredDocument
        fields = (
            'id', 'service', 'document_name', 'description', 'is_required',
            'allowed_file_types', 'max_file_size_mb', 'order', 'created_at',
        )
        read_only_fields = ('id', 'created_at')
        extra_kwargs = {'service': {'required': False}}


class ESevaiApplicationStepSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiApplicationStep
        fields = (
            'id', 'service', 'step_number', 'title', 'description',
            'instruction', 'image', 'image_url', 'is_active',
        )
        read_only_fields = ('id', 'service', 'image_url')

    def get_image_url(self, obj):
        if obj.image:
            image_url = obj.image.url
        else:
            filenames = GUIDE_IMAGES.get(obj.service.steps_media_name, ())
            if obj.step_number < 1 or obj.step_number > len(filenames):
                return None
            filename = filenames[obj.step_number - 1]
            image_path = Path(settings.MEDIA_ROOT) / 'esevai' / 'application_steps' / filename
            if not image_path.is_file():
                return None
            image_url = f'{settings.MEDIA_URL.rstrip("/")}/esevai/application_steps/{filename}'

        request = self.context.get('request')
        return request.build_absolute_uri(image_url) if request else image_url

    def validate_image(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value, {'jpg', 'jpeg', 'png', 'webp'})
        return value


class ESevaiServiceListSerializer(serializers.ModelSerializer):
    """Lightweight — used for the public service catalog / admin table."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    document_count = serializers.SerializerMethodField()
    service_image_url = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiService
        fields = (
            'id', 'category', 'category_name', 'name', 'short_description',
            'description', 'service_fee', 'payment_required', 'processing_time',
            'is_active', 'document_count', 'created_at', 'steps_media_name',
            'service_image_url',
        )

    def get_document_count(self, obj):
        return obj.required_documents.count()

    def get_service_image_url(self, obj):
        if not obj.service_image:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.service_image.url) if request else obj.service_image.url


class ESevaiServiceDetailSerializer(serializers.ModelSerializer):
    """Full service detail, including required documents — used on the
    service-detail / apply page and the admin edit form."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    required_documents = ESevaiRequiredDocumentSerializer(many=True, read_only=True)
    application_steps = serializers.SerializerMethodField()
    service_image_url = serializers.SerializerMethodField()
    payment_qr_code_url = serializers.SerializerMethodField()
    steps_media_url = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiService
        fields = (
            'id', 'category', 'category_name', 'name', 'description',
            'short_description', 'service_fee', 'payment_required',
            'service_image', 'service_image_url',
            'payment_qr_code', 'payment_qr_code_url', 'processing_time',
            'instructions', 'terms', 'is_active', 'required_documents',
            'guide_description', 'guide_eligibility', 'guide_notes',
            'official_portal_url', 'steps_media_name', 'steps_media_url', 'application_steps',
            'created_by', 'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'created_by', 'created_at', 'updated_at')

    def get_service_image_url(self, obj):
        if not obj.service_image:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.service_image.url) if request else obj.service_image.url

    def get_application_steps(self, obj):
        steps = obj.application_steps.filter(is_active=True)
        return ESevaiApplicationStepSerializer(steps, many=True, context=self.context).data

    def get_payment_qr_code_url(self, obj):
        if not obj.payment_qr_code:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.payment_qr_code.url) if request else obj.payment_qr_code.url

    def get_steps_media_url(self, obj):
        if not obj.steps_media_name:
            return None
        media_dir = Path(settings.MEDIA_ROOT) / 'esevai' / 'application_steps'
        for extension in ('pdf', 'png', 'jpg', 'jpeg', 'webp'):
            file_path = media_dir / f'{obj.steps_media_name}.{extension}'
            if file_path.is_file():
                relative_url = f'{settings.MEDIA_URL.rstrip("/")}/esevai/application_steps/{file_path.name}'
                request = self.context.get('request')
                return request.build_absolute_uri(relative_url) if request else relative_url
        return None

    def validate_service_image(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value, {'jpg', 'jpeg', 'png', 'webp'})
        return value

    def validate_payment_qr_code(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value, {'jpg', 'jpeg', 'png', 'webp'})
        return value


# ── Application documents ────────────────────────────────────────────────────

class ESevaiApplicationDocumentSerializer(serializers.ModelSerializer):
    uploaded_file = serializers.SerializerMethodField()
    file_url = serializers.SerializerMethodField()
    file_size_bytes = serializers.SerializerMethodField()
    file_name = serializers.SerializerMethodField()
    file_width = serializers.SerializerMethodField()
    file_height = serializers.SerializerMethodField()
    uploaded_by_name = serializers.CharField(source='uploaded_by.full_name', read_only=True)
    verified_by_name = serializers.CharField(source='verified_by.full_name', read_only=True)

    class Meta:
        model = ESevaiApplicationDocument
        fields = (
            'id', 'application', 'required_document', 'document_name', 'is_required',
            'uploaded_file', 'file_url', 'file_size_bytes', 'file_name', 'file_width', 'file_height',
            'verification_status', 'rejection_reason',
            'uploaded_by', 'uploaded_by_name', 'uploaded_at',
            'verified_by', 'verified_by_name', 'verified_at',
        )
        read_only_fields = (
            'id', 'application', 'required_document', 'document_name', 'is_required',
            'uploaded_by', 'uploaded_at', 'verified_by', 'verified_at',
        )

    def get_file_size_bytes(self, obj):
        try:
            return obj.uploaded_file.size if obj.uploaded_file else None
        except (ValueError, OSError):
            return None

    def get_file_name(self, obj):
        return obj.uploaded_file.name.rsplit('/', 1)[-1] if obj.uploaded_file else None

    def get_file_width(self, obj):
        return _image_dimensions(obj.uploaded_file)[0]

    def get_file_height(self, obj):
        return _image_dimensions(obj.uploaded_file)[1]

    def get_file_url(self, obj):
        if not obj.uploaded_file:
            return None
        request = self.context.get('request')
        return _secure_file_url('document', obj.pk, request)

    def get_uploaded_file(self, obj):
        return self.get_file_url(obj)


class ESevaiPaymentSerializer(serializers.ModelSerializer):
    payment_screenshot = serializers.SerializerMethodField()
    screenshot_url = serializers.SerializerMethodField()
    file_size_bytes = serializers.SerializerMethodField()
    file_name = serializers.SerializerMethodField()
    file_width = serializers.SerializerMethodField()
    file_height = serializers.SerializerMethodField()
    verified_by_name = serializers.CharField(source='verified_by.full_name', read_only=True)

    class Meta:
        model = ESevaiPayment
        fields = (
            'id', 'application', 'amount', 'payment_screenshot', 'screenshot_url',
            'file_size_bytes', 'file_name', 'file_width', 'file_height',
            'payment_status', 'verification_remark', 'verified_by', 'verified_by_name',
            'verified_at', 'uploaded_at', 'created_at',
        )
        read_only_fields = (
            'id', 'application', 'amount', 'payment_status', 'verified_by',
            'verified_at', 'uploaded_at', 'created_at',
        )

    def get_file_size_bytes(self, obj):
        try:
            return obj.payment_screenshot.size if obj.payment_screenshot else None
        except (ValueError, OSError):
            return None

    def get_file_name(self, obj):
        return obj.payment_screenshot.name.rsplit('/', 1)[-1] if obj.payment_screenshot else None

    def get_file_width(self, obj):
        return _image_dimensions(obj.payment_screenshot)[0]

    def get_file_height(self, obj):
        return _image_dimensions(obj.payment_screenshot)[1]

    def get_screenshot_url(self, obj):
        if not obj.payment_screenshot:
            return None
        request = self.context.get('request')
        return _secure_file_url('payment', obj.pk, request)

    def get_payment_screenshot(self, obj):
        return self.get_screenshot_url(obj)


class ESevaiDigitalSignatureSerializer(serializers.ModelSerializer):
    signature_image = serializers.SerializerMethodField()
    signature_url = serializers.SerializerMethodField()
    file_size_bytes = serializers.SerializerMethodField()
    file_name = serializers.SerializerMethodField()
    file_width = serializers.SerializerMethodField()
    file_height = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiDigitalSignature
        fields = (
            'id', 'application', 'signature_image', 'signature_url',
            'file_size_bytes', 'file_name', 'file_width', 'file_height', 'created_at',
        )
        read_only_fields = ('id', 'application', 'created_at')

    def get_file_width(self, obj):
        return _image_dimensions(obj.signature_image)[0]

    def get_file_height(self, obj):
        return _image_dimensions(obj.signature_image)[1]

    def get_file_size_bytes(self, obj):
        try:
            return obj.signature_image.size if obj.signature_image else None
        except (ValueError, OSError):
            return None

    def get_file_name(self, obj):
        return obj.signature_image.name.rsplit('/', 1)[-1] if obj.signature_image else None

    def get_signature_url(self, obj):
        if not obj.signature_image:
            return None
        request = self.context.get('request')
        return _secure_file_url('signature', obj.pk, request)

    def get_signature_image(self, obj):
        return self.get_signature_url(obj)


class ESevaiTimelineSerializer(serializers.ModelSerializer):
    performed_by_name = serializers.CharField(source='performed_by.full_name', read_only=True)
    performed_by_role = serializers.CharField(source='performed_by.role', read_only=True)

    class Meta:
        model = ESevaiApplicationTimeline
        fields = (
            'id', 'action', 'status_at_time', 'remarks',
            'performed_by', 'performed_by_name', 'performed_by_role', 'created_at',
        )
        read_only_fields = fields


# ── Applications ──────────────────────────────────────────────────────────────

class ESevaiApplicationListSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    category_name = serializers.CharField(source='service.category.name', read_only=True)
    applicant_full_name = serializers.CharField(source='applicant.full_name', read_only=True)
    assigned_member_name = serializers.CharField(source='assigned_member.full_name', read_only=True)

    class Meta:
        model = ESevaiApplication
        fields = (
            'id', 'application_number', 'service', 'service_name', 'category_name',
            'applicant', 'applicant_full_name', 'beneficiary_name',
            'assigned_member', 'assigned_member_name',
            'status', 'payment_status', 'submitted_at', 'completed_at',
            'created_at', 'updated_at',
        )


class ESevaiApplicationDetailSerializer(serializers.ModelSerializer):
    final_document = serializers.SerializerMethodField()
    service = ESevaiServiceDetailSerializer(read_only=True)
    applicant = UserLiteSerializer(read_only=True)
    assigned_member = UserLiteSerializer(read_only=True)
    documents = ESevaiApplicationDocumentSerializer(many=True, read_only=True)
    payment = ESevaiPaymentSerializer(read_only=True)
    signature = ESevaiDigitalSignatureSerializer(read_only=True)
    timeline = ESevaiTimelineSerializer(many=True, read_only=True)
    final_document_url = serializers.SerializerMethodField()
    final_document_size_bytes = serializers.SerializerMethodField()
    final_document_name = serializers.SerializerMethodField()
    mandatory_documents_complete = serializers.SerializerMethodField()

    class Meta:
        model = ESevaiApplication
        fields = (
            'id', 'application_number', 'service', 'applicant',
            'applicant_name', 'applicant_mobile', 'applicant_email', 'applicant_address',
            'beneficiary_name', 'beneficiary_mobile', 'beneficiary_relation',
            'assigned_member', 'assigned_at', 'status', 'payment_status',
            'rejection_reason', 'additional_documents_note', 'member_remarks',
            'final_document', 'final_document_url', 'final_document_size_bytes', 'final_document_name',
            'documents', 'payment', 'signature', 'timeline',
            'mandatory_documents_complete',
            'submitted_at', 'completed_at', 'created_at', 'updated_at',
        )

    def get_final_document_url(self, obj):
        if not obj.final_document:
            return None
        request = self.context.get('request')
        return _secure_file_url('final_document', obj.pk, request)

    def get_final_document(self, obj):
        return self.get_final_document_url(obj)

    def get_final_document_size_bytes(self, obj):
        try:
            return obj.final_document.size if obj.final_document else None
        except (ValueError, OSError):
            return None

    def get_final_document_name(self, obj):
        return obj.final_document.name.rsplit('/', 1)[-1] if obj.final_document else None

    def get_mandatory_documents_complete(self, obj):
        return obj.mandatory_documents_complete()


class ESevaiApplicationCreateSerializer(serializers.ModelSerializer):
    """
    Creates a Draft application for a service. Applicant details are
    auto-filled server-side from the logged-in user's profile unless
    explicitly overridden here.
    """
    class Meta:
        model = ESevaiApplication
        fields = (
            'service',
            'applicant_name', 'applicant_mobile', 'applicant_email', 'applicant_address',
            'beneficiary_name', 'beneficiary_mobile', 'beneficiary_relation',
        )
        extra_kwargs = {
            'applicant_name': {'required': False},
            'applicant_mobile': {'required': False},
            'applicant_email': {'required': False},
            'applicant_address': {'required': False},
            'beneficiary_name': {'required': False},
            'beneficiary_mobile': {'required': False},
        }

    def validate_service(self, value):
        if not value.is_active:
            raise serializers.ValidationError('This service is currently inactive.')
        return value


class ESevaiRejectSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(required=True, min_length=5)


class ESevaiStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ESevaiApplication.STATUS_CHOICES, required=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class ESevaiAssignSerializer(serializers.Serializer):
    member_id = serializers.IntegerField(required=True)


class ESevaiRequestDocumentsSerializer(serializers.Serializer):
    note = serializers.CharField(required=True, min_length=5)


class ESevaiDocumentVerifySerializer(serializers.Serializer):
    STATUS_CHOICES = [
        (ESevaiApplicationDocument.VERIFICATION_VERIFIED, 'Verified'),
        (ESevaiApplicationDocument.VERIFICATION_REJECTED, 'Rejected'),
        (ESevaiApplicationDocument.VERIFICATION_REUPLOAD_REQUIRED, 'Requires Re-upload'),
    ]
    verification_status = serializers.ChoiceField(choices=STATUS_CHOICES, required=True)
    rejection_reason = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs['verification_status'] in (
            ESevaiApplicationDocument.VERIFICATION_REJECTED,
            ESevaiApplicationDocument.VERIFICATION_REUPLOAD_REQUIRED,
        ) and not attrs.get('rejection_reason'):
            raise serializers.ValidationError({'rejection_reason': 'A reason is required.'})
        return attrs


class ESevaiPaymentVerifySerializer(serializers.Serializer):
    STATUS_CHOICES = [
        (ESevaiPayment.STATUS_VERIFIED, 'Verified'),
        (ESevaiPayment.STATUS_REJECTED, 'Rejected'),
    ]
    payment_status = serializers.ChoiceField(choices=STATUS_CHOICES, required=True)
    verification_remark = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs['payment_status'] == ESevaiPayment.STATUS_REJECTED and not attrs.get('verification_remark'):
            raise serializers.ValidationError({'verification_remark': 'A reason is required for rejection.'})
        return attrs


class ESevaiCompleteSerializer(serializers.Serializer):
    remarks = serializers.CharField(required=False, allow_blank=True)
    final_document = serializers.FileField(required=False)

    def validate_final_document(self, value):
        if value is not None:
            from core.validators import validate_upload
            validate_upload(value)
        return value
