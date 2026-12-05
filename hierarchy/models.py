from django.db import models
from django.utils import timezone


class LeaderLevel(models.Model):
    """
    Admin-defined leader levels.
    e.g. Level 1=Street, Level 2=Village, Level 3=Taluk ...
    """
    name = models.CharField(max_length=100, unique=True)      # "Street Leader"
    short_name = models.CharField(max_length=30)               # "Street"
    level_order = models.PositiveIntegerField(unique=True)     # 1=lowest, 7=highest
    member_threshold = models.PositiveIntegerField(default=7)  # promote when count >= this
    parent_level = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='child_levels'
    )  # Street's parent = Village
    color = models.CharField(max_length=20, default='#6366f1')  # for UI badge
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['level_order']

    def __str__(self):
        return f"L{self.level_order} — {self.name} (threshold: {self.member_threshold})"


class LeaderLevelPermission(models.Model):
    """
    Granular permissions per leader level per module.
    Controls what each leader level can do in the UI.
    """
    MODULE_CHOICES = [
        ('tickets', 'Tickets'),
        ('members', 'Members'),
        ('referrals', 'Referrals'),
        ('services', 'Services'),
        ('notifications', 'Notifications'),
        ('profile', 'Profile'),
        ('promotions', 'Promotions'),
        ('reports', 'Reports'),
        ('work_org', 'Work & Organisations'),
    ]

    leader_level = models.ForeignKey(
        LeaderLevel, on_delete=models.CASCADE, related_name='permissions'
    )
    module = models.CharField(max_length=50, choices=MODULE_CHOICES)
    can_view = models.BooleanField(default=True)
    can_create = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_reject = models.BooleanField(default=False)   # ticket rejection
    can_approve = models.BooleanField(default=False)  # promotion approval
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('leader_level', 'module')
        ordering = ['leader_level__level_order', 'module']

    def __str__(self):
        return f"{self.leader_level.name} — {self.module}"


class LeaderProfile(models.Model):
    """
    Extends a User with leader-level assignment and hierarchy placement.
    Every user with role='leader' gets one of these.
    """
    user = models.OneToOneField(
        'accounts.User', on_delete=models.CASCADE, related_name='leader_profile'
    )
    leader_level = models.ForeignKey(
        LeaderLevel, on_delete=models.PROTECT, related_name='leaders'
    )
    # The leader directly above this one in the hierarchy
    parent_leader = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='sub_leaders'
    )
    # Personal stars = their own ticket ratings
    personal_stars = models.IntegerField(default=0)
    personal_tickets_rated = models.PositiveIntegerField(default=0)
    # Performance stars = sum of all stars from users below them
    performance_stars = models.IntegerField(default=0)

    is_active = models.BooleanField(default=True)
    promoted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['leader_level__level_order', 'created_at']

    def __str__(self):
        return f"{self.user.full_name} [{self.leader_level.name}]"

    def get_member_count(self):
        """Count of direct members/sub-leaders under this leader."""
        from accounts.models import User
        return User.objects.filter(
            referred_by=self.user,
            is_active=True
        ).count()

    def is_promotion_due(self):
        """True if member count has reached the threshold."""
        return self.get_member_count() >= self.leader_level.member_threshold

    def get_all_sub_user_ids(self):
        """
        Recursively get all user IDs below this leader in the hierarchy.
        Used for ticket visibility and performance star calculation.
        """
        from accounts.models import User
        result = set()
        queue = [self.user.id]
        while queue:
            current_id = queue.pop()
            children = User.objects.filter(
                referred_by_id=current_id
            ).values_list('id', flat=True)
            for cid in children:
                if cid not in result:
                    result.add(cid)
                    queue.append(cid)
        return result

    def recalculate_performance_stars(self):
        """Recalculate performance_stars = sum of star_count of all users below."""
        from accounts.models import User
        sub_ids = self.get_all_sub_user_ids()
        total = User.objects.filter(id__in=sub_ids).aggregate(
            total=models.Sum('star_count')
        )['total'] or 0
        self.performance_stars = total
        self.save(update_fields=['performance_stars'])
        return total


class PromotionRequest(models.Model):
    """
    When a leader's member threshold is reached, a promotion request is created.
    The leader nominates a member, the parent leader approves.
    """
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    # The leader whose group is full
    requesting_leader = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='promotion_requests_sent'
    )
    # The member being nominated for promotion
    nominee = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='promotion_nominations'
    )
    # The level the nominee will be promoted TO
    target_level = models.ForeignKey(
        LeaderLevel, on_delete=models.CASCADE
    )
    # Members the requesting leader chose to move to new leader's group
    members_to_transfer = models.ManyToManyField(
        'accounts.User',
        related_name='pending_transfers',
        blank=True
    )
    # The approver (parent leader)
    approver = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='promotion_requests_to_approve'
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    rejection_reason = models.TextField(blank=True)
    # System-suggested nominee (highest star member)
    suggested_nominee = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='promotion_suggestions'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return (
            f"Promote {self.nominee.full_name} to "
            f"{self.target_level.name} — {self.status}"
        )


class MemberTransferLog(models.Model):
    """
    Records which members were transferred to which new leader after promotion.
    Preserves referral history while tracking the organizational move.
    """
    promotion_request = models.ForeignKey(
        PromotionRequest, on_delete=models.CASCADE, related_name='transfer_logs'
    )
    member = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='transfer_logs'
    )
    from_leader = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='transfers_out'
    )
    to_leader = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='transfers_in'
    )
    transferred_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return (
            f"{self.member.full_name}: "
            f"{self.from_leader.full_name} → {self.to_leader.full_name}"
        )


class TicketProgressUpdate(models.Model):
    """
    Members and leaders can post progress updates on a ticket at any time.
    """
    ticket = models.ForeignKey(
        'tickets.Ticket', on_delete=models.CASCADE,
        related_name='progress_updates'
    )
    author = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE,
        related_name='progress_updates'
    )
    note = models.TextField()
    attachment = models.FileField(
        upload_to='ticket_progress/', null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"[{self.ticket.title}] {self.author.full_name} @ {self.created_at:%Y-%m-%d %H:%M}"