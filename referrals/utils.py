from django.utils import timezone
from django.db import transaction


ROLE_PREFIX = {
    'leader': 'L',
    'member': 'M',
    'beneficiary': 'B',
    'admin': 'A',
}


def generate_referral_code(user_role: str, area) -> tuple:
    """
    Generate referral code + referral token.
    Returns (referral_code, referral_token).

    referral_code: meaningful internal code e.g. 2026_05_15_91_33_600033_L01
    referral_token: random opaque 16-char token used in public URLs

    Sequence (##) is per area+role, global (never resets).
    Date is the registration date of this specific user.
    """
    from accounts.models import User
    from referrals.token_utils import generate_referral_token

    prefix = ROLE_PREFIX.get(user_role)
    if not prefix:
        raise ValueError(f"Role '{user_role}' does not get a referral code")

    today = timezone.localdate()
    date_str = today.strftime('%Y_%m_%d')
    country_code = area.district.state.country.code
    state_code = area.district.state.code
    pin_code = area.pin_code

    with transaction.atomic():
        existing_count = User.objects.select_for_update().filter(
            role=user_role,
            area=area,
            referral_code__isnull=False
        ).count()
        sequence = existing_count + 1
        seq_str = f"{prefix}{sequence:02d}"
        code = f"{date_str}_{country_code}_{state_code}_{pin_code}_{seq_str}"

        # Generate unique token
        token = generate_referral_token()
        # Ensure uniqueness (collision is astronomically unlikely but be safe)
        while User.objects.filter(referral_token=token).exists():
            token = generate_referral_token()

        return code, token


def validate_referral_link(referrer_token: str):
    """
    Validate a referral link by the PUBLIC TOKEN (not the internal code).
    Returns (referrer_user, error_message).
    Delegates to token_utils.resolve_token_to_user for lookup.
    """
    from referrals.token_utils import resolve_token_to_user

    user, error = resolve_token_to_user(referrer_token)
    if error:
        return None, error

    if not user.is_active:
        return None, "The user who shared this link is currently inactive. Please contact the administrator."

    return user, None


def get_allowed_roles_for_referrer(referrer_role: str) -> list:
    """
    Returns the roles a referrer is allowed to create.
    Admin → leader, member, beneficiary (any area, but only one leader per area)
    Leader → member, beneficiary (only within their own area)
    Member → beneficiary only (only within their own area)
    """
    mapping = {
        'admin': ['leader', 'member', 'beneficiary'],
        'super_admin': ['leader', 'member', 'beneficiary'],
        'leader': ['member', 'beneficiary'],
        'member': ['beneficiary'],
    }
    return mapping.get(referrer_role, [])