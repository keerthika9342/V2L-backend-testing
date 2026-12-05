"""
Shared, fail-safe helper for creating in-app notifications.

A notification is always a SIDE EFFECT of some primary action (accepting
an invite, creating a user, approving a challenge, etc.) — it must never
be able to take down that primary action if notification creation itself
fails for any reason (a bad FK, a missing column from an unapplied
migration, a database hiccup, whatever). Every place in the codebase that
creates a Notification should go through this helper instead of calling
Notification.objects.create(...) directly.
"""

import logging

from .models import Notification

logger = logging.getLogger(__name__)


def safe_notify(**kwargs):
    """
    Create a Notification, swallowing and logging any error instead of
    raising. Accepts the same keyword arguments as Notification(...) /
    Notification.objects.create(...) (recipient, notification_type, title,
    message, and any optional FK like ticket, referral_request,
    esevai_application, etc.).

    Returns the created Notification on success, or None if it failed —
    callers should not depend on the return value for anything other than
    logging/debugging, since the whole point is that failure here must
    never affect the caller's own success path.
    """
    recipient = kwargs.get('recipient')
    if recipient is None:
        return None
    try:
        return Notification.objects.create(**kwargs)
    except Exception:
        logger.exception(
            'Failed to create notification (type=%s) for user %s',
            kwargs.get('notification_type'), getattr(recipient, 'id', recipient),
        )
        return None
