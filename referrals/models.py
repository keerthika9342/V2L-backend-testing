from django.db import models
from django.utils import timezone


class ReferralRequest(models.Model):
    """
    Holds a pending registration request from someone who clicked a referral link.
    Must be approved by the referrer (Leader/Member) before account is created.
    """
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_EXPIRED = 'expired'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_EXPIRED, 'Expired'),
    ]

    INTENDED_ROLE_CHOICES = [
        ('leader', 'Leader'),
        ('member', 'Member'),
        ('beneficiary', 'Beneficiary'),
    ]

    # Who sent the referral link
    referrer = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='referral_requests_sent'
    )
    # Filled form data (stored until approved)
    full_name = models.CharField(max_length=150)
    email = models.EmailField()
    mobile = models.CharField(max_length=15)
    age = models.PositiveIntegerField(null=True, blank=True)
    dob = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, blank=True)
    blood_group = models.CharField(max_length=3, blank=True)
    street = models.CharField(max_length=255, blank=True)
    address = models.TextField(blank=True)
    primary_contact = models.CharField(max_length=15, blank=True)
    profile_photo = models.ImageField(upload_to='pending_profiles/', null=True, blank=True)
    id_proof = models.FileField(upload_to='pending_id_proofs/', null=True, blank=True)
    # Password stored as hash until account created
    password_hash = models.CharField(max_length=128)

    # Area is inherited from referrer
    area = models.ForeignKey('geo.Area', on_delete=models.CASCADE)

    # Approval
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    intended_role = models.CharField(
        max_length=20, choices=INTENDED_ROLE_CHOICES, null=True, blank=True
    )
    rejection_reason = models.TextField(blank=True)

    # The created user after approval
    created_user = models.OneToOneField(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='referral_request'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Request: {self.full_name} via {self.referrer.full_name} ({self.status})"


class NavbarPermission(models.Model):
    """
    Admin-controlled enable/disable for each sidebar tab and its actions per role.
    """
    ROLE_CHOICES = [
        ('leader', 'Leader'),
        ('member', 'Member'),
        ('beneficiary', 'Beneficiary'),
    ]

    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    tab_key = models.CharField(max_length=50, help_text="e.g. 'tickets', 'profile', 'services'")
    tab_label = models.CharField(max_length=100)
    can_view = models.BooleanField(default=True)
    can_create = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('role', 'tab_key')
        ordering = ['role', 'tab_key']

    def __str__(self):
        return f"{self.role} — {self.tab_key}"