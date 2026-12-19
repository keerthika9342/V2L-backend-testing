import re

from django.core.validators import validate_email
from django.core.exceptions import ValidationError

# Match the public address syntax used by both registration forms.
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.(?:[A-Za-z](?:[A-Za-z-]{0,61}[A-Za-z])|[xX][nN]--[A-Za-z0-9](?:[A-Za-z0-9-]{0,57}[A-Za-z0-9])?)")


def validate_registration_email(value):
    """Validate ordinary public email addresses, not mailbox ownership."""
    validate_email(value)
    local, _ = value.rsplit('@', 1)
    if len(value) > 254 or len(local) > 64 or not EMAIL_PATTERN.fullmatch(value):
        raise ValidationError('Enter a valid email address with a public domain.')
