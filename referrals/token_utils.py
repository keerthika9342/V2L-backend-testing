"""
Referral token utilities.

Internally we store the meaningful referral_code (e.g. 2026_05_15_91_33_600033_L01).
Publicly (in URLs, UI for non-super-admin) we show a referral_token — a short,
random-looking, URL-safe string that maps to the user.

The token is generated once when a referral_code is assigned and never changes.
It is stored on the User model as referral_token.

Super Admin sees the real referral_code.
All other roles see only the token.
"""

import secrets
import string


def generate_referral_token() -> str:
    """
    Generate a cryptographically random 16-character URL-safe token.
    Example: 'aB3xQ7mR2nKpW9vY'
    Completely opaque — reveals nothing about the user's area, role, or sequence.
    62 characters ^ 16 positions = ~4.7 * 10^28 possible combinations.
    """
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(16))


def get_display_code(user, requesting_user) -> str:
    """
    Returns what the requesting_user should see as the 'referral identifier'.
    - Super Admin → sees the real internal referral_code
    - Everyone else → sees the opaque referral_token
    """
    if requesting_user and requesting_user.role == 'super_admin':
        return user.referral_code
    return user.referral_token


def get_public_link(user, base_url: str) -> str:
    """
    Build the public referral registration link using the token.
    Always uses token — never exposes the real referral_code in URLs.
    Returns None if the user has no token yet.
    """
    if not user.referral_token:
        return None
    return f"{base_url}/register?ref={user.referral_token}"


def get_referral_display(user, requesting_user) -> dict:
    """
    Returns a dict with both the display code and the public link.
    Used by API views to build the referral info response.
    """
    from django.conf import settings
    portal_url = getattr(settings, 'USER_PORTAL_URL', 'http://localhost:3001')

    is_super_admin = requesting_user and requesting_user.role == 'super_admin'

    return {
        # What to show in the UI as the "code"
        'display_code': user.referral_code if is_super_admin else user.referral_token,
        # The actual token used in links (always token, never real code)
        'referral_token': user.referral_token,
        # Real internal code — only populated for super_admin
        'referral_code': user.referral_code if is_super_admin else None,
        # Full shareable link
        'referral_link': get_public_link(user, portal_url),
    }


def resolve_token_to_user(token: str):
    """
    Given a token from a referral URL, find the corresponding user.
    Tries token lookup first, then falls back to real code for super_admin only.
    Returns (user, error_message).
    """
    from django.contrib.auth import get_user_model
    User = get_user_model()

    # Primary: look up by public token
    user = User.objects.filter(referral_token=token, is_active=True).first()

    if not user:
        # Fallback: super_admin may share real code directly
        user = User.objects.filter(
            referral_code=token,
            role='super_admin',
            is_active=True
        ).first()

    if not user:
        return None, "Invalid referral link."

    if user.role == 'beneficiary':
        return None, "Beneficiaries cannot refer other users."

    return user, None


def ensure_token(user) -> str:
    """
    Ensure a user has a referral_token. Generates one if missing.
    Saves and returns the token.
    Useful for backfilling existing users.
    """
    if user.referral_token:
        return user.referral_token

    from django.contrib.auth import get_user_model
    User = get_user_model()

    token = generate_referral_token()
    while User.objects.filter(referral_token=token).exists():
        token = generate_referral_token()

    user.referral_token = token
    user.save(update_fields=['referral_token'])
    return token