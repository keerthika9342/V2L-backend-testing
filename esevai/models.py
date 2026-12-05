from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


# ── Admin-managed catalog ───────────────────────────────────────────────────

class ESevaiCategory(models.Model):
    """Admin-managed service category (Aadhaar Services, Certificates, ...)."""
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'E-Sevai Category'
        verbose_name_plural = 'E-Sevai Categories'

    def __str__(self):
        return self.name


class ESevaiService(models.Model):
    """
    A single government-service offering. Fully admin-managed — no service
    is ever hardcoded. Admin can add/edit/deactivate services at any time.
    """
    category = models.ForeignKey(
        ESevaiCategory, on_delete=models.PROTECT, related_name='services'
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    short_description = models.CharField(max_length=255, blank=True)
    service_image = models.ImageField(
        upload_to='esevai/service_images/', null=True, blank=True,
        help_text="Service image stored in media/esevai/service_images/"
    )

    service_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    payment_required = models.BooleanField(default=False)
    payment_qr_code = models.ImageField(
        upload_to='esevai/payment_qr/', null=True, blank=True
    )

    processing_time = models.CharField(
        max_length=100, blank=True,
        help_text="e.g. '3-5 working days'"
    )
    instructions = models.TextField(
        blank=True, help_text="Important instructions shown on the service page"
    )
    terms = models.TextField(blank=True, help_text="Terms & conditions")

    guide_description = models.TextField(
        blank=True, help_text="Citizen-friendly description shown in the application guide"
    )
    guide_eligibility = models.TextField(
        blank=True, help_text="Eligibility information shown in the application guide"
    )
    guide_notes = models.TextField(
        blank=True, help_text="Important notes shown in the application guide"
    )
    official_portal_url = models.URLField(
        blank=True, help_text="Official government application portal, if applicable"
    )
    steps_media_name = models.SlugField(
        max_length=160, blank=True,
        help_text="Basename of the guide file in media/esevai/application_steps/"
    )

    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_services_created'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['category__name', 'name']
        verbose_name = 'E-Sevai Service'
        verbose_name_plural = 'E-Sevai Services'

    def __str__(self):
        return f"{self.name} ({self.category.name})"


class ESevaiRequiredDocument(models.Model):
    """A document requirement attached to a service, defined dynamically by Admin."""
    service = models.ForeignKey(
        ESevaiService, on_delete=models.CASCADE, related_name='required_documents'
    )
    document_name = models.CharField(max_length=150)
    description = models.CharField(max_length=255, blank=True)
    is_required = models.BooleanField(default=True)
    allowed_file_types = models.CharField(
        max_length=100, default='pdf,jpg,jpeg,png',
        help_text="Comma-separated extensions, e.g. pdf,jpg,jpeg,png"
    )
    max_file_size_mb = models.PositiveIntegerField(default=5)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'E-Sevai Required Document'
        verbose_name_plural = 'E-Sevai Required Documents'

    def __str__(self):
        req = 'Required' if self.is_required else 'Optional'
        return f"{self.document_name} ({req}) — {self.service.name}"

    def allowed_extensions(self):
        return [e.strip().lower().lstrip('.') for e in self.allowed_file_types.split(',') if e.strip()]


class ESevaiApplicationStep(models.Model):
    """An ordered, admin-managed step in a service application guide."""
    service = models.ForeignKey(
        ESevaiService, on_delete=models.CASCADE, related_name='application_steps'
    )
    step_number = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    description = models.TextField()
    instruction = models.TextField(blank=True)
    image = models.ImageField(upload_to='esevai/application_steps/', null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['step_number', 'id']
        verbose_name = 'E-Sevai Application Step'
        verbose_name_plural = 'E-Sevai Application Steps'

    def __str__(self):
        return f"{self.service.name} - Step {self.step_number}: {self.title}"


@receiver(post_save, sender=ESevaiService)
def create_default_application_steps(sender, instance, created, **kwargs):
    """Give newly created services an editable guide skeleton automatically."""
    if not created:
        return
    steps = (
        ('Select the required service', 'Open the E-Sevai page and find the government service you want to apply for.', 'Choose the service that matches your requirement.'),
        ('Open View Details', 'Click View Details to view complete service information, eligibility, required documents, and instructions.', 'Read the service information before starting.'),
        ('Click Steps for Apply', 'Open the complete application procedure from the service details page.', 'Follow each visual step for this service.'),
        ('Follow the application procedure', 'Complete the official application form, enter applicant details, upload documents, and submit the request.', 'Keep your documents and mobile phone ready.'),
        ('Review the application', 'Check the entered information and uploaded documents before final submission.', 'Correct any mistake before submitting.'),
        ('Save the acknowledgement', 'Save or download the acknowledgement and application reference number.', 'Use the reference number to track your application.'),
        ('Apply Now', 'When you are ready, click Apply Now to start the application on this website.', 'Make sure you understand the procedure before beginning.'),
    )
    ESevaiApplicationStep.objects.bulk_create([
        ESevaiApplicationStep(
            service=instance, step_number=number, title=title,
            description=description, instruction=instruction,
        )
        for number, (title, description, instruction) in enumerate(steps, start=1)
    ])


# ── Applications ─────────────────────────────────────────────────────────────

class ESevaiApplication(models.Model):
    STATUS_DRAFT = 'draft'
    STATUS_SUBMITTED = 'submitted'
    STATUS_PAYMENT_PENDING = 'payment_pending'
    STATUS_PAYMENT_VERIFICATION = 'payment_verification'
    STATUS_UNDER_REVIEW = 'under_review'
    STATUS_DOCUMENTS_REQUIRED = 'documents_required'
    STATUS_DOCUMENT_VERIFICATION = 'document_verification'
    STATUS_ASSIGNED = 'assigned'
    STATUS_PROCESSING = 'processing'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_SUBMITTED, 'Submitted'),
        (STATUS_PAYMENT_PENDING, 'Payment Pending'),
        (STATUS_PAYMENT_VERIFICATION, 'Payment Verification'),
        (STATUS_UNDER_REVIEW, 'Under Review'),
        (STATUS_DOCUMENTS_REQUIRED, 'Documents Required'),
        (STATUS_DOCUMENT_VERIFICATION, 'Document Verification'),
        (STATUS_ASSIGNED, 'Assigned'),
        (STATUS_PROCESSING, 'Processing'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    ACTIVE_STATUSES = [
        STATUS_SUBMITTED, STATUS_PAYMENT_PENDING, STATUS_PAYMENT_VERIFICATION,
        STATUS_UNDER_REVIEW, STATUS_DOCUMENTS_REQUIRED, STATUS_DOCUMENT_VERIFICATION,
        STATUS_ASSIGNED, STATUS_PROCESSING,
    ]

    PAYMENT_NOT_REQUIRED = 'not_required'
    PAYMENT_PENDING = 'pending'
    PAYMENT_SCREENSHOT_UPLOADED = 'screenshot_uploaded'
    PAYMENT_UNDER_VERIFICATION = 'under_verification'
    PAYMENT_VERIFIED = 'verified'
    PAYMENT_REJECTED = 'rejected'

    PAYMENT_STATUS_CHOICES = [
        (PAYMENT_NOT_REQUIRED, 'Not Required'),
        (PAYMENT_PENDING, 'Payment Pending'),
        (PAYMENT_SCREENSHOT_UPLOADED, 'Payment Screenshot Uploaded'),
        (PAYMENT_UNDER_VERIFICATION, 'Payment Under Verification'),
        (PAYMENT_VERIFIED, 'Payment Verified'),
        (PAYMENT_REJECTED, 'Payment Rejected'),
    ]

    application_number = models.CharField(max_length=30, unique=True, editable=False)
    service = models.ForeignKey(
        ESevaiService, on_delete=models.PROTECT, related_name='applications'
    )

    # The logged-in user who filed the application
    applicant = models.ForeignKey(
        'accounts.User', on_delete=models.PROTECT, related_name='esevai_applications'
    )

    # Snapshot of applicant/beneficiary details at time of application.
    # Auto-filled from the user profile, editable only where appropriate.
    applicant_name = models.CharField(max_length=150)
    applicant_mobile = models.CharField(max_length=15)
    applicant_email = models.EmailField(blank=True)
    applicant_address = models.TextField(blank=True)

    # Beneficiary info — defaults to the applicant, editable if applying on
    # someone else's behalf (e.g. a family member).
    beneficiary_name = models.CharField(max_length=150)
    beneficiary_mobile = models.CharField(max_length=15, blank=True)
    beneficiary_relation = models.CharField(
        max_length=50, blank=True,
        help_text="Relation to applicant if different, e.g. 'Self', 'Father'"
    )

    assigned_member = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_assigned_applications'
    )
    assigned_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    payment_status = models.CharField(
        max_length=30, choices=PAYMENT_STATUS_CHOICES, default=PAYMENT_NOT_REQUIRED
    )

    rejection_reason = models.TextField(blank=True)
    additional_documents_note = models.TextField(
        blank=True, help_text="What additional documents/info were requested"
    )
    member_remarks = models.TextField(blank=True)

    # Final government-issued document, uploaded by member/admin on completion
    final_document = models.FileField(
        upload_to='esevai/final_documents/', null=True, blank=True
    )

    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'E-Sevai Application'
        verbose_name_plural = 'E-Sevai Applications'
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['payment_status']),
            models.Index(fields=['application_number']),
        ]

    def __str__(self):
        return f"{self.application_number} — {self.service.name} ({self.status})"

    @staticmethod
    def generate_application_number():
        """ESV-<year>-<zero-padded sequence>, e.g. ESV-2026-000001"""
        year = timezone.now().year
        prefix = f"ESV-{year}-"
        last = (
            ESevaiApplication.objects
            .filter(application_number__startswith=prefix)
            .order_by('-application_number')
            .first()
        )
        if last:
            try:
                seq = int(last.application_number.replace(prefix, '')) + 1
            except ValueError:
                seq = 1
        else:
            seq = 1
        return f"{prefix}{seq:06d}"

    def is_editable(self):
        return self.status == self.STATUS_DRAFT

    def mandatory_documents_complete(self):
        required = self.documents.filter(is_required=True)
        if not required.exists():
            return True
        return not required.exclude(
            verification_status__in=[
                ESevaiApplicationDocument.VERIFICATION_UPLOADED,
                ESevaiApplicationDocument.VERIFICATION_VERIFIED,
            ]
        ).exists()

    def has_signature(self):
        return ESevaiDigitalSignature.objects.filter(application=self).exists()

    def payment_ready_for_submission(self):
        if not self.service.payment_required:
            return True
        return hasattr(self, 'payment') and bool(self.payment.payment_screenshot)


class ESevaiApplicationDocument(models.Model):
    """One uploaded document instance tied to an application."""
    VERIFICATION_NOT_UPLOADED = 'not_uploaded'
    VERIFICATION_UPLOADED = 'uploaded'
    VERIFICATION_REUPLOAD_REQUIRED = 'reupload_required'
    VERIFICATION_VERIFIED = 'verified'
    VERIFICATION_REJECTED = 'rejected'

    VERIFICATION_CHOICES = [
        (VERIFICATION_NOT_UPLOADED, 'Not Uploaded'),
        (VERIFICATION_UPLOADED, 'Uploaded'),
        (VERIFICATION_REUPLOAD_REQUIRED, 'Re-upload Required'),
        (VERIFICATION_VERIFIED, 'Verified'),
        (VERIFICATION_REJECTED, 'Rejected'),
    ]

    application = models.ForeignKey(
        ESevaiApplication, on_delete=models.CASCADE, related_name='documents'
    )
    required_document = models.ForeignKey(
        ESevaiRequiredDocument, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='application_documents'
    )
    # Snapshot fields — survive even if admin later edits/deletes the requirement
    document_name = models.CharField(max_length=150)
    is_required = models.BooleanField(default=True)

    uploaded_file = models.FileField(upload_to='esevai/documents/', null=True, blank=True)
    verification_status = models.CharField(
        max_length=20, choices=VERIFICATION_CHOICES, default=VERIFICATION_NOT_UPLOADED
    )
    rejection_reason = models.TextField(blank=True)

    uploaded_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_documents_uploaded'
    )
    uploaded_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_documents_verified'
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['id']
        verbose_name = 'E-Sevai Application Document'
        verbose_name_plural = 'E-Sevai Application Documents'

    def __str__(self):
        return f"{self.document_name} — {self.application.application_number}"


class ESevaiPayment(models.Model):
    """Payment record for an application requiring payment."""
    STATUS_PENDING = 'pending'
    STATUS_SCREENSHOT_UPLOADED = 'screenshot_uploaded'
    STATUS_UNDER_VERIFICATION = 'under_verification'
    STATUS_VERIFIED = 'verified'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Payment Pending'),
        (STATUS_SCREENSHOT_UPLOADED, 'Payment Screenshot Uploaded'),
        (STATUS_UNDER_VERIFICATION, 'Payment Under Verification'),
        (STATUS_VERIFIED, 'Payment Verified'),
        (STATUS_REJECTED, 'Payment Rejected'),
    ]

    application = models.OneToOneField(
        ESevaiApplication, on_delete=models.CASCADE, related_name='payment'
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_screenshot = models.ImageField(
        upload_to='esevai/payment_screenshots/', null=True, blank=True
    )
    payment_status = models.CharField(
        max_length=30, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    verification_remark = models.TextField(blank=True)
    verified_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_payments_verified'
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    uploaded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'E-Sevai Payment'
        verbose_name_plural = 'E-Sevai Payments'

    def __str__(self):
        return f"Payment for {self.application.application_number} — {self.payment_status}"


class ESevaiDigitalSignature(models.Model):
    """The beneficiary's digital signature captured for an application."""
    application = models.OneToOneField(
        ESevaiApplication, on_delete=models.CASCADE, related_name='signature'
    )
    signature_image = models.ImageField(upload_to='esevai/signatures/')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'E-Sevai Digital Signature'
        verbose_name_plural = 'E-Sevai Digital Signatures'

    def __str__(self):
        return f"Signature — {self.application.application_number}"


class ESevaiApplicationTimeline(models.Model):
    """
    Permanent, append-only activity log for an application.
    Every status change / action must be recorded here.
    """
    application = models.ForeignKey(
        ESevaiApplication, on_delete=models.CASCADE, related_name='timeline'
    )
    action = models.CharField(max_length=255)
    status_at_time = models.CharField(max_length=30, blank=True)
    remarks = models.TextField(blank=True)
    performed_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='esevai_timeline_actions'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        verbose_name = 'E-Sevai Application Timeline Entry'
        verbose_name_plural = 'E-Sevai Application Timeline Entries'

    def __str__(self):
        return f"{self.application.application_number}: {self.action}"
