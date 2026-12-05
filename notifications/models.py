from django.db import models


class Notification(models.Model):
    TYPE_REFERRAL_REQUEST = 'referral_request'
    TYPE_TICKET_PUBLISHED = 'ticket_published'
    TYPE_MEMBER_REQUEST = 'member_request'
    TYPE_TICKET_ACCEPTED = 'ticket_accepted'
    TYPE_RESOLUTION_SUBMITTED = 'resolution_submitted'
    TYPE_TICKET_RESOLVED = 'ticket_resolved'
    TYPE_ESCALATION_LEADER = 'escalation_leader'
    TYPE_ESCALATION_ADMIN = 'escalation_admin'
    TYPE_EXTENSION_REQUEST = 'extension_request'
    TYPE_WITHDRAWAL_REQUEST = 'withdrawal_request'
    TYPE_INACTIVE_REFERRER = 'inactive_referrer'
    TYPE_ORG_SUBMITTED  = 'org_submitted'
    TYPE_ORG_APPROVED   = 'org_approved'
    TYPE_ORG_REJECTED   = 'org_rejected'
    TYPE_JOB_POST       = 'job_post'
    TYPE_EVENT_TEAM_MEMBER_ADDED = 'event_team_member_added'
    TYPE_EVENT_TEAM_MEMBER_REMOVED = 'event_team_member_removed'
    TYPE_EVENT_TEAM_INVITE = 'event_team_invite'
    TYPE_EVENT_TEAM_INVITE_ACCEPTED = 'event_team_invite_accepted'
    TYPE_EVENT_TEAM_INVITE_DECLINED = 'event_team_invite_declined'
    TYPE_EVENT_TEAM_COMPLETE = 'event_team_complete'
    TYPE_EVENT_CHALLENGE_REQUEST = 'event_challenge_request'
    TYPE_EVENT_CHALLENGE_APPROVED = 'event_challenge_approved'
    TYPE_EVENT_CHALLENGE_REJECTED = 'event_challenge_rejected'
    TYPE_ESEVAI_SUBMITTED = 'esevai_submitted'
    TYPE_ESEVAI_PAYMENT_UPLOADED = 'esevai_payment_uploaded'
    TYPE_ESEVAI_PAYMENT_VERIFIED = 'esevai_payment_verified'
    TYPE_ESEVAI_PAYMENT_REJECTED = 'esevai_payment_rejected'
    TYPE_ESEVAI_ASSIGNED = 'esevai_assigned'
    TYPE_ESEVAI_DOCUMENT_REJECTED = 'esevai_document_rejected'
    TYPE_ESEVAI_DOCUMENTS_REQUESTED = 'esevai_documents_requested'
    TYPE_ESEVAI_DOCUMENT_UPLOADED = 'esevai_document_uploaded'
    TYPE_ESEVAI_STATUS_CHANGED = 'esevai_status_changed'
    TYPE_ESEVAI_APPROVED = 'esevai_approved'
    TYPE_ESEVAI_REJECTED = 'esevai_rejected'
    TYPE_ESEVAI_COMPLETED = 'esevai_completed'

    TYPE_CHOICES = [
        (TYPE_REFERRAL_REQUEST, 'New Referral Request'),
        (TYPE_TICKET_PUBLISHED, 'Ticket Published'),
        (TYPE_MEMBER_REQUEST, 'Member Requested Ticket'),
        (TYPE_TICKET_ACCEPTED, 'Ticket Accepted'),
        (TYPE_RESOLUTION_SUBMITTED, 'Resolution Submitted'),
        (TYPE_TICKET_RESOLVED, 'Ticket Resolved'),
        (TYPE_ESCALATION_LEADER, 'Ticket Escalated to Leader'),
        (TYPE_ESCALATION_ADMIN, 'Ticket Escalated to Admin'),
        (TYPE_EXTENSION_REQUEST, 'Extension Requested'),
        (TYPE_WITHDRAWAL_REQUEST, 'Withdrawal Requested'),
        (TYPE_INACTIVE_REFERRER, 'Inactive Referrer Link Used'),
        (TYPE_ORG_SUBMITTED,  'Organisation Submitted'),
        (TYPE_ORG_APPROVED,   'Organisation Approved'),
        (TYPE_ORG_REJECTED,   'Organisation Rejected'),
        (TYPE_JOB_POST,       'New Job Post'),
        (TYPE_EVENT_TEAM_MEMBER_ADDED,   'Added to Event Team'),
        (TYPE_EVENT_TEAM_MEMBER_REMOVED, 'Removed from Event Team'),
        (TYPE_EVENT_TEAM_INVITE,          'Team Invite Received'),
        (TYPE_EVENT_TEAM_INVITE_ACCEPTED, 'Team Invite Accepted'),
        (TYPE_EVENT_TEAM_INVITE_DECLINED, 'Team Invite Declined'),
        (TYPE_EVENT_TEAM_COMPLETE,        'Team Squad Complete'),
        (TYPE_EVENT_CHALLENGE_REQUEST,   'Event Challenge Request'),
        (TYPE_EVENT_CHALLENGE_APPROVED,  'Event Challenge Approved'),
        (TYPE_EVENT_CHALLENGE_REJECTED,  'Event Challenge Rejected'),
        (TYPE_ESEVAI_SUBMITTED,           'E-Sevai Application Submitted'),
        (TYPE_ESEVAI_PAYMENT_UPLOADED,    'E-Sevai Payment Screenshot Uploaded'),
        (TYPE_ESEVAI_PAYMENT_VERIFIED,    'E-Sevai Payment Verified'),
        (TYPE_ESEVAI_PAYMENT_REJECTED,    'E-Sevai Payment Rejected'),
        (TYPE_ESEVAI_ASSIGNED,            'E-Sevai Application Assigned'),
        (TYPE_ESEVAI_DOCUMENT_REJECTED,   'E-Sevai Document Rejected'),
        (TYPE_ESEVAI_DOCUMENTS_REQUESTED, 'E-Sevai Additional Documents Requested'),
        (TYPE_ESEVAI_DOCUMENT_UPLOADED,   'E-Sevai Document Uploaded'),
        (TYPE_ESEVAI_STATUS_CHANGED,      'E-Sevai Status Changed'),
        (TYPE_ESEVAI_APPROVED,            'E-Sevai Application Approved'),
        (TYPE_ESEVAI_REJECTED,            'E-Sevai Application Rejected'),
        (TYPE_ESEVAI_COMPLETED,           'E-Sevai Application Completed'),
    ]

    recipient = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='notifications'
    )
    notification_type = models.CharField(max_length=30, choices=TYPE_CHOICES)
    title = models.CharField(max_length=200)
    message = models.TextField()
    is_read = models.BooleanField(default=False)

    # Optional references
    ticket = models.ForeignKey(
        'tickets.Ticket', on_delete=models.CASCADE,
        null=True, blank=True, related_name='notifications'
    )
    referral_request = models.ForeignKey(
        'referrals.ReferralRequest', on_delete=models.CASCADE,
        null=True, blank=True
    )
    esevai_application = models.ForeignKey(
        'esevai.ESevaiApplication', on_delete=models.CASCADE,
        null=True, blank=True, related_name='notifications'
    )
    # Lets a "New Team Challenge" notification carry Accept/Reject actions
    # directly on the notification card, instead of forcing the recipient
    # to first navigate to their team page to respond.
    challenge_request = models.ForeignKey(
        'events.ChallengeRequest', on_delete=models.CASCADE,
        null=True, blank=True, related_name='notifications'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.notification_type}] → {self.recipient.full_name}"
