from django.db import models
from django.utils import timezone


class Ticket(models.Model):
    # Raiser roles
    RAISED_BY_BENEFICIARY = 'beneficiary'
    RAISED_BY_LEADER = 'leader'
    RAISED_BY_MEMBER = 'member'

    RAISER_CHOICES = [
        (RAISED_BY_BENEFICIARY, 'Beneficiary'),
        (RAISED_BY_LEADER, 'Leader'),
        (RAISED_BY_MEMBER, 'Member'),
    ]

    # Scope — same end-to-end flow either way, but lets a person flag that
    # the ticket is about their own personal problem rather than a general
    # community/public issue, so it can be filtered/reported on separately.
    # Scope — General and Self follow genuinely different resolution flows:
    #  - Self: a personal problem. The raiser (or their leader) hand-picks one
    #    member from those who express interest, and works with them 1:1
    #    (TicketMemberRequest → BeneficiarySelectMemberView → assign_member).
    #    This is the app's original ticket flow.
    #  - General: a public/community problem. Any member can claim and solve
    #    it directly — first to claim it gets it (ClaimTicketView) — no
    #    request/selection round-trip, since it isn't anyone's personal issue.
    SCOPE_GENERAL = 'general'
    SCOPE_SELF = 'self'

    SCOPE_CHOICES = [
        (SCOPE_GENERAL, 'General'),
        (SCOPE_SELF, 'Self'),
    ]

    # Status flow
    STATUS_PENDING_LEADER = 'pending_leader'       # waiting for leader to publish/reject
    STATUS_PENDING_MEMBER = 'pending_member'        # published, waiting for member to accept
    STATUS_IN_PROGRESS = 'in_progress'             # member accepted, timer running
    STATUS_PENDING_APPROVAL = 'pending_approval'   # member submitted proof, waiting beneficiary
    STATUS_RESOLVED = 'resolved'                   # beneficiary approved + rated
    STATUS_REJECTED = 'rejected'                   # rejected by leader or admin
    STATUS_WITHDRAWN = 'withdrawn'                 # withdrawn by member

    STATUS_CHOICES = [
        (STATUS_PENDING_LEADER, 'Pending Leader Review'),
        (STATUS_PENDING_MEMBER, 'Pending Member Acceptance'),
        (STATUS_IN_PROGRESS, 'In Progress'),
        (STATUS_PENDING_APPROVAL, 'Pending Beneficiary Approval'),
        (STATUS_RESOLVED, 'Resolved'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_WITHDRAWN, 'Withdrawn'),
    ]

    # Core fields
    title = models.CharField(max_length=255)
    description = models.TextField()
    proof = models.FileField(upload_to='ticket_proofs/', null=True, blank=True)
    service = models.ForeignKey('services.Service', on_delete=models.PROTECT, related_name='tickets')
    area = models.ForeignKey('geo.Area', on_delete=models.PROTECT, related_name='tickets')

    raised_by = models.ForeignKey(
        'accounts.User', on_delete=models.PROTECT, related_name='tickets_raised'
    )
    raiser_role = models.CharField(max_length=20, choices=RAISER_CHOICES)
    raised_for = models.CharField(max_length=10, choices=SCOPE_CHOICES, default=SCOPE_SELF)

    # Leader who oversees this ticket
    leader = models.ForeignKey(
        'accounts.User', on_delete=models.PROTECT,
        related_name='tickets_overseen', null=True, blank=True
    )

    # Assigned member (after beneficiary accepts)
    assigned_member = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='tickets_assigned'
    )

    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_PENDING_MEMBER)
    # Payment placeholder — when payment is added, set this True and gate auto-publish
    payment_required = models.BooleanField(default=False)
    payment_completed = models.BooleanField(default=False)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)   # when member accepted
    sla_deadline = models.DateTimeField(null=True, blank=True)  # accepted_at + sla_days
    resolved_at = models.DateTimeField(null=True, blank=True)

    # Escalation tracking
    leader_notified_at = models.DateTimeField(null=True, blank=True)   # day 2
    admin_notified_at = models.DateTimeField(null=True, blank=True)    # day 4

    # Rejection/withdrawal
    rejection_reason = models.TextField(blank=True)
    rejected_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='tickets_rejected'
    )

    # Resolution proof from member
    resolution_proof = models.FileField(upload_to='resolution_proofs/', null=True, blank=True)
    resolution_note = models.TextField(blank=True)

    # Rating from beneficiary
    rating = models.IntegerField(null=True, blank=True)   # -5 to +5
    rating_comment = models.TextField(blank=True)
    rated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.status}] {self.title} — {self.raised_by.full_name}"

    def publish(self):
        """Publish ticket — auto-called on creation unless payment_required."""
        self.status = self.STATUS_PENDING_MEMBER
        self.published_at = timezone.now()
        self.save(update_fields=['status', 'published_at'])

    def assign_member(self, member):
        from django.utils import timezone
        from datetime import timedelta
        self.assigned_member = member
        self.status = self.STATUS_IN_PROGRESS
        self.accepted_at = timezone.now()
        self.sla_deadline = self.accepted_at + timedelta(days=self.service.sla_days)
        self.save(update_fields=['assigned_member', 'status', 'accepted_at', 'sla_deadline'])

    def is_overdue(self):
        if self.sla_deadline and self.status == self.STATUS_IN_PROGRESS:
            return timezone.now() > self.sla_deadline
        return False


class TicketMemberRequest(models.Model):
    """Tracks which members have expressed interest in resolving a ticket."""
    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_ACCEPTED, 'Accepted'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='member_requests')
    member = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='ticket_requests'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('ticket', 'member')
        ordering = ['-requested_at']

    def __str__(self):
        return f"{self.member.full_name} → {self.ticket.title} ({self.status})"


class TicketExtensionRequest(models.Model):
    """Member requests extra time to resolve a ticket."""
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='extension_requests')
    member = models.ForeignKey('accounts.User', on_delete=models.CASCADE)
    reason = models.TextField()
    extra_days = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Extension: {self.ticket.title} by {self.member.full_name}"


class TicketWithdrawalRequest(models.Model):
    """Member requests to withdraw from a ticket."""
    STATUS_PENDING = 'pending'
    STATUS_ALLOWED_NO_PENALTY = 'allowed_no_penalty'
    STATUS_ALLOWED_WITH_PENALTY = 'allowed_with_penalty'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_ALLOWED_NO_PENALTY, 'Allowed — No Star Penalty'),
        (STATUS_ALLOWED_WITH_PENALTY, 'Allowed — With Star Penalty'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='withdrawal_requests')
    member = models.ForeignKey('accounts.User', on_delete=models.CASCADE)
    reason = models.TextField()
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default=STATUS_PENDING)
    leader_response_reason = models.TextField(blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Withdrawal: {self.ticket.title} by {self.member.full_name}"