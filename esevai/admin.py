from django.contrib import admin
from .models import (
    ESevaiCategory, ESevaiService, ESevaiRequiredDocument, ESevaiApplicationStep,
    ESevaiApplication, ESevaiApplicationDocument, ESevaiPayment,
    ESevaiDigitalSignature, ESevaiApplicationTimeline,
)


class ESevaiRequiredDocumentInline(admin.TabularInline):
    model = ESevaiRequiredDocument
    extra = 1


class ESevaiApplicationStepInline(admin.StackedInline):
    model = ESevaiApplicationStep
    extra = 1
    fields = (
        'step_number', 'title', 'description', 'instruction',
        'image', 'is_active',
    )


@admin.register(ESevaiCategory)
class ESevaiCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('name',)


@admin.register(ESevaiService)
class ESevaiServiceAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'service_fee', 'payment_required', 'is_active', 'created_at')
    list_filter = ('category', 'is_active', 'payment_required')
    search_fields = ('name', 'description')
    fieldsets = (
        (None, {'fields': (
            'category', 'name', 'description', 'short_description',
            'service_image',
            'service_fee', 'payment_required', 'payment_qr_code',
            'processing_time', 'instructions', 'terms', 'is_active',
        )}),
        ('Application guide', {'fields': (
            'guide_description', 'guide_eligibility', 'guide_notes',
            'official_portal_url', 'steps_media_name',
        )}),
    )
    inlines = [ESevaiRequiredDocumentInline, ESevaiApplicationStepInline]


class ESevaiApplicationDocumentInline(admin.TabularInline):
    model = ESevaiApplicationDocument
    extra = 0
    readonly_fields = ('document_name', 'uploaded_by', 'uploaded_at', 'verified_by', 'verified_at')


class ESevaiApplicationTimelineInline(admin.TabularInline):
    model = ESevaiApplicationTimeline
    extra = 0
    readonly_fields = ('action', 'status_at_time', 'remarks', 'performed_by', 'created_at')
    can_delete = False


@admin.register(ESevaiApplication)
class ESevaiApplicationAdmin(admin.ModelAdmin):
    list_display = (
        'application_number', 'service', 'applicant', 'assigned_member',
        'status', 'payment_status', 'submitted_at', 'created_at',
    )
    list_filter = ('status', 'payment_status', 'service')
    search_fields = ('application_number', 'applicant_name', 'beneficiary_name')
    readonly_fields = ('application_number', 'created_at', 'updated_at')
    inlines = [ESevaiApplicationDocumentInline, ESevaiApplicationTimelineInline]


@admin.register(ESevaiPayment)
class ESevaiPaymentAdmin(admin.ModelAdmin):
    list_display = ('application', 'amount', 'payment_status', 'verified_by', 'verified_at')
    list_filter = ('payment_status',)


admin.site.register(ESevaiDigitalSignature)
