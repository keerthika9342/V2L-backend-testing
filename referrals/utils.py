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
    from geo.models import State
    from referrals.token_utils import generate_referral_token

    prefix = ROLE_PREFIX.get(user_role)
    if not prefix:
        raise ValueError(f"Role '{user_role}' does not get a referral code")

    today = timezone.localdate()
    date_str = today.strftime('%Y_%m_%d')
    country_code = area.district.state.country.code
    state_code = area.district.state.code
    # Revenue/village areas can legitimately have no PIN. Use their stable
    # database ID in that case rather than sharing the literal "None".
    pin_code = (area.pin_code or '').strip() or f"AREA{area.pk}"
    code_prefix = f"{date_str}_{country_code}_{state_code}_{pin_code}_{prefix}"

    with transaction.atomic():
        # Lock the state row (the code namespace spans districts). A COUNT()
        # on a select_for_update queryset does not lock any rows. API callers
        # hold the surrounding transaction until the new User is saved.
        State.objects.select_for_update().get(pk=area.district.state_id)
        existing_count = User.objects.filter(
            role=user_role,
            area=area,
            referral_code__isnull=False
        ).count()
        sequence = existing_count + 1
        code = f"{code_prefix}{sequence:02d}"
        # Existing codes are globally unique; deleted users and repeated PINs
        # across districts can leave the area count behind existing sequences.
        while User.objects.filter(referral_code=code).exists():
            sequence += 1
            code = f"{code_prefix}{sequence:02d}"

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