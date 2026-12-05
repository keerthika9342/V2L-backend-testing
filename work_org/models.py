from django.db import models
from django.utils import timezone


# ── Skill categories (admin-managed) ──────────────────────────────────────

class SkillCategory(models.Model):
    """Admin-managed list of individual skills (Carpenter, Electrician, Plumber…)"""
    name = models.CharField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Skill categories'

    def __str__(self):
        return self.name


# ── User skills ────────────────────────────────────────────────────────────

class UserSkill(models.Model):
    """Any user (including beneficiary) can optionally list their skills."""
    user = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='skills'
    )
    skill = models.ForeignKey(
        SkillCategory, on_delete=models.CASCADE, related_name='user_skills'
    )
    description = models.TextField(blank=True)  # optional extra detail
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'skill')
        ordering = ['-added_at']

    def __str__(self):
        return f"{self.user.full_name} — {self.skill.name}"


# ── Organisation categories (admin-managed) ────────────────────────────────

class OrgCategory(models.Model):
    """Admin-managed organisation category (IT Company, NGO, School…)"""
    name = models.CharField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Org categories'

    def __str__(self):
        return self.name


# ── Organisation ───────────────────────────────────────────────────────────

class Organisation(models.Model):
    """
    Any non-beneficiary user can create one or more organisations.
    Approval follows the same leader-level chain as promotions.
    """
    STATUS_PENDING   = 'pending'
    STATUS_APPROVED  = 'approved'
    STATUS_REJECTED  = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING,  'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    owner = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='organisations'
    )
    name          = models.CharField(max_length=200)
    category      = models.ForeignKey(
        OrgCategory, on_delete=models.PROTECT, related_name='organisations'
    )
    description   = models.TextField(blank=True)
    logo          = models.ImageField(upload_to='org_logos/', null=True, blank=True)
    website       = models.URLField(blank=True)
    email         = models.EmailField(blank=True)
    phone         = models.CharField(max_length=20, blank=True)
    address       = models.TextField(blank=True)

    # Pincode-based area (auto-detected from owner, editable)
    area = models.ForeignKey(
        'geo.Area', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='organisations'
    )

    # Approval state
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    current_approver = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='orgs_to_approve'
    )
    rejection_reason = models.TextField(blank=True)
    approved_at      = models.DateTimeField(null=True, blank=True)
    rejected_at      = models.DateTimeField(null=True, blank=True)

    is_active  = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.owner.full_name}) — {self.status}"


class OrgApprovalLog(models.Model):
    """Audit trail of every approval step for an organisation."""
    ACTION_APPROVED  = 'approved'
    ACTION_REJECTED  = 'rejected'
    ACTION_FORWARDED = 'forwarded'

    ACTION_CHOICES = [
        (ACTION_APPROVED,  'Approved'),
        (ACTION_REJECTED,  'Rejected'),
        (ACTION_FORWARDED, 'Forwarded'),
    ]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name='approval_logs'
    )
    actor  = models.ForeignKey('accounts.User', on_delete=models.CASCADE)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    note   = models.TextField(blank=True)
    acted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['acted_at']

    def __str__(self):
        return f"{self.organisation.name} — {self.action} by {self.actor.full_name}"


# ── Organisation posts ─────────────────────────────────────────────────────

class OrgPost(models.Model):
    """
    An approved organisation can post jobs, announcements, events,
    or products/services. Posts carry zone targeting.
    """
    POST_JOB          = 'job'
    POST_ANNOUNCEMENT = 'announcement'
    POST_EVENT        = 'event'
    POST_PRODUCT      = 'product'

    POST_TYPE_CHOICES = [
        (POST_JOB,          'Job'),
        (POST_ANNOUNCEMENT, 'Announcement'),
        (POST_EVENT,        'Event'),
        (POST_PRODUCT,      'Product / Service'),
    ]

    ZONE_ALL      = 'all'
    ZONE_SPECIFIC = 'specific'

    ZONE_CHOICES = [
        (ZONE_ALL,      'All zones'),
        (ZONE_SPECIFIC, 'Specific zones'),
    ]

    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name='posts'
    )
    post_type = models.CharField(max_length=20, choices=POST_TYPE_CHOICES)
    title     = models.CharField(max_length=255)
    content   = models.TextField()
    image     = models.ImageField(upload_to='org_post_images/', null=True, blank=True)

    # Zone targeting
    zone_type = models.CharField(max_length=20, choices=ZONE_CHOICES, default=ZONE_ALL)
    target_areas = models.ManyToManyField(
        'geo.Area', blank=True, related_name='org_posts'
    )  # only used when zone_type='specific'

    # Edit tracking
    is_edited    = models.BooleanField(default=False)
    last_edited_at = models.DateTimeField(null=True, blank=True)

    is_active  = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.post_type}] {self.title} — {self.organisation.name}"

    def save(self, *args, **kwargs):
        if self.pk:
            # Only mark as edited if actual content changed (not on first save)
            original = OrgPost.objects.filter(pk=self.pk).first()
            if original and (original.title != self.title or original.content != self.content):
                self.is_edited = True
                self.last_edited_at = timezone.now()
        super().save(*args, **kwargs)


# ── Job applications ───────────────────────────────────────────────────────

class JobApplication(models.Model):
    """
    Any user (including beneficiary) can apply to a job post.
    Applicant fills basic details and optionally uploads a resume.
    """
    STATUS_PENDING   = 'pending'
    STATUS_REVIEWED  = 'reviewed'
    STATUS_SHORTLISTED = 'shortlisted'
    STATUS_REJECTED  = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING,     'Pending'),
        (STATUS_REVIEWED,    'Reviewed'),
        (STATUS_SHORTLISTED, 'Shortlisted'),
        (STATUS_REJECTED,    'Rejected'),
    ]

    post        = models.ForeignKey(
        OrgPost, on_delete=models.CASCADE, related_name='applications'
    )
    applicant   = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='job_applications'
    )

    # Basic details form
    full_name   = models.CharField(max_length=150)
    email       = models.EmailField()
    mobile      = models.CharField(max_length=20)
    cover_note  = models.TextField(blank=True)
    resume      = models.FileField(upload_to='resumes/', null=True, blank=True)

    status     = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'applicant')
        ordering = ['-applied_at']

    def __str__(self):
        return f"{self.applicant.full_name} → {self.post.title}"
