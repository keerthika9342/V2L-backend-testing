from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model

User = get_user_model()


class Command(BaseCommand):
    help = 'Generate referral_token for all existing users who have a referral_code but no token'

    def handle(self, *args, **options):
        from referrals.token_utils import generate_referral_token

        users_needing_token = User.objects.filter(
            referral_code__isnull=False,
            referral_token__isnull=True
        ).exclude(referral_code='')

        count = users_needing_token.count()
        self.stdout.write(f'Found {count} users needing tokens...')

        updated = 0
        for user in users_needing_token:
            token = generate_referral_token()
            # Ensure uniqueness
            while User.objects.filter(referral_token=token).exists():
                token = generate_referral_token()
            user.referral_token = token
            user.save(update_fields=['referral_token'])
            updated += 1
            self.stdout.write(f'  ✓ {user.full_name} ({user.role}) → {token}')

        self.stdout.write(self.style.SUCCESS(
            f'\nDone. Generated tokens for {updated} users.'
        ))