from celery import shared_task
from django.utils import timezone
from datetime import timedelta


@shared_task
def check_ticket_escalations():
    """
    Runs every hour via Celery Beat.
    Day 2: notify the direct leader above the ticket
    Day 4: notify next level up
    Day 6: notify admin
    Also checks promotion threshold for all leaders.
    """
    from tickets.models import Ticket
    from notifications.models import Notification
    from notifications.utils import safe_notify
    from accounts.models import User

    now = timezone.now()

    def notify(recipient, title, message, ticket=None):
        safe_notify(
            recipient=recipient,
            notification_type=Notification.TYPE_ESCALATION_LEADER,
            title=title,
            message=message,
            ticket=ticket
        )

    def get_leader_above(user):
        """Walk up referred_by to find next leader."""
        current = user.referred_by if user else None
        while current:
            if current.role == 'leader':
                return current
            current = current.referred_by
        return None

    # Tickets with no member accepted after 2 days
    stale_tickets = Ticket.objects.filter(
        status=Ticket.STATUS_PENDING_MEMBER,
        published_at__lte=now - timedelta(days=2),
        leader_notified_at__isnull=True,
    )
    for ticket in stale_tickets:
        # Find direct leader above raiser
        leader = get_leader_above(ticket.raised_by)
        if leader:
            notify(leader, 'Ticket needs attention',
                   f'"{ticket.title}" has no member response after 2 days.', ticket)
        ticket.leader_notified_at = now
        ticket.save(update_fields=['leader_notified_at'])

    # Day 4 — escalate to next level leader
    day4_tickets = Ticket.objects.filter(
        status=Ticket.STATUS_PENDING_MEMBER,
        published_at__lte=now - timedelta(days=4),
        admin_notified_at__isnull=True,
        leader_notified_at__isnull=False,
    )
    for ticket in day4_tickets:
        leader = get_leader_above(ticket.raised_by)
        next_leader = get_leader_above(leader) if leader else None
        if next_leader:
            notify(next_leader, 'Escalated ticket',
                   f'"{ticket.title}" still unresolved after 4 days.', ticket)
        else:
            # No higher leader — go to admin
            for admin in User.objects.filter(role__in=['admin', 'super_admin'], is_active=True):
                safe_notify(
                    recipient=admin,
                    notification_type=Notification.TYPE_ESCALATION_ADMIN,
                    title='Ticket escalated to admin',
                    message=f'"{ticket.title}" unresolved after 4 days.',
                    ticket=ticket
                )
        ticket.admin_notified_at = now
        ticket.save(update_fields=['admin_notified_at'])

    # Day 6 — always notify admin
    day6_tickets = Ticket.objects.filter(
        status=Ticket.STATUS_PENDING_MEMBER,
        published_at__lte=now - timedelta(days=6),
        admin_notified_at__isnull=False,
    ).exclude(
        notifications__notification_type=Notification.TYPE_ESCALATION_ADMIN,
        notifications__recipient__role__in=['admin', 'super_admin'],
    )
    for ticket in day6_tickets:
        for admin in User.objects.filter(role__in=['admin', 'super_admin'], is_active=True):
            safe_notify(
                recipient=admin,
                notification_type=Notification.TYPE_ESCALATION_ADMIN,
                title='Ticket escalated — day 6',
                message=f'"{ticket.title}" still unresolved after 6 days. Immediate attention needed.',
                ticket=ticket
            )

    # Check promotion thresholds for all active leaders
    check_promotion_thresholds.delay()

    return f"Escalation check complete at {now}"


@shared_task
def check_promotion_thresholds():
    """
    Check all leaders to see if their member count has reached the threshold.
    Notifies the leader and admin if promotion is due.
    """
    from hierarchy.models import LeaderProfile
    from notifications.models import Notification
    from notifications.utils import safe_notify

    profiles = LeaderProfile.objects.filter(
        is_active=True
    ).select_related('user', 'leader_level')

    for profile in profiles:
        if profile.is_promotion_due():
            # Check if there's already a pending promotion request
            from hierarchy.models import PromotionRequest
            has_pending = PromotionRequest.objects.filter(
                requesting_leader=profile.user,
                status=PromotionRequest.STATUS_PENDING
            ).exists()

            if not has_pending:
                # Find highest-star member as suggestion
                from accounts.models import User
                suggested = User.objects.filter(
                    referred_by=profile.user,
                    is_active=True,
                    role='member'
                ).order_by('-star_count').first()

                safe_notify(
                    recipient=profile.user,
                    notification_type=Notification.TYPE_REFERRAL_REQUEST,
                    title='⬆️ Promotion threshold reached!',
                    message=(
                        f'You now have {profile.get_member_count()} members '
                        f'(threshold: {profile.leader_level.member_threshold}). '
                        f'Please nominate a member for promotion.'
                        + (f' Suggested: {suggested.full_name} ({suggested.star_count} ⭐).'
                           if suggested else '')
                    ),
                )