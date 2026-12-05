"""
Seeds Leaders, Members, and Beneficiaries per area — split out from
seed_data.py's _seed_users() and _ensure_leader_profile(). Same data
and logic; set SEED_USER_PASSWORD before creating accounts.

Place at: accounts/management/commands/seed_users.py

Run after seed_geo (needs Areas to exist). Safe to run before or after
setup_hierarchy — if leader levels don't exist yet, leader profiles are
just skipped here and get backfilled automatically the next time
setup_hierarchy runs (same tolerant behaviour as the original seed_data.py).

Usage:
    python manage.py seed_users
"""
import hashlib

from decouple import config
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

# Adyar intentionally has NO leader so it shows as amber on the map.
AREA_SEED_PLAN = [
    {'area': 'Anna Nagar', 'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
    {'area': 'Velachery',  'leader_count': 1, 'member_count': 3, 'beneficiary_count': 5},
    {'area': 'T Nagar',    'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
    {'area': 'Adyar',      'leader_count': 0, 'member_count': 0, 'beneficiary_count': 2},
    {'area': 'Porur',      'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
    {'area': 'Chromepet',  'leader_count': 1, 'member_count': 1, 'beneficiary_count': 2},
]


class Command(BaseCommand):
    help = 'Seed Leaders, Members, and Beneficiaries for each seeded area'

    @transaction.atomic
    def handle(self, *args, **options):
        password = config('SEED_USER_PASSWORD', default='')
        if not password:
            raise CommandError('Set SEED_USER_PASSWORD before creating seeded accounts.')

        from geo.models import Area
        from accounts.models import User
        from referrals.utils import generate_referral_code

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== Seeding Users ===\n'))

        areas = {a.name: a for a in Area.objects.all()}
        if not areas:
            self.stdout.write(self.style.WARNING(
                'No areas found — run `python manage.py seed_geo` first.'
            ))
            return

        def make_seed_spec(area_name, role, index):
            key = ''.join(ch for ch in area_name.lower() if ch.isalnum())
            salt = int(hashlib.md5(key.encode('utf-8')).hexdigest()[:6], 16)
            if role == 'leader':
                full_name = f'Leader {area_name} {index}'
                email = f'leader.{key}.{index}@v2l.local'
                mobile = f'98{(salt + index) % 9000000 + 1000000}'
                gender = 'M' if index % 2 else 'F'
            elif role == 'member':
                full_name = f'Member {area_name} {index}'
                email = f'member.{key}.{index}@v2l.local'
                mobile = f'99{(salt + index) % 9000000 + 1000000}'
                gender = 'F' if index % 2 else 'M'
            else:
                full_name = f'Beneficiary {area_name} {index}'
                email = f'beneficiary.{key}.{index}@v2l.local'
                mobile = f'90{(salt + index) % 9000000 + 1000000}'
                gender = 'M' if index % 2 else 'F'
            return {'full_name': full_name, 'email': email, 'mobile': mobile, 'gender': gender}

        def make_user(email, mobile, full_name, role, area, gender='M', referred_by=None):
            existing = (
                User.objects.filter(email=email).first()
                or User.objects.filter(mobile=mobile).first()
            )
            if existing:
                if existing.email == email and existing.role == role:
                    existing.set_password(password)
                    existing.save(update_fields=['password'])
                self.stdout.write(f'    [skip] {existing.full_name} already exists ({existing.email})')
                return existing

            ref_code, ref_token = None, None
            if role != 'beneficiary':
                ref_code, ref_token = generate_referral_code(role, area)

            user = User(
                email=email,
                mobile=mobile,
                full_name=full_name,
                role=role,
                gender=gender,
                area=area,
                is_active=True,
                is_staff=(role in ('admin', 'super_admin')),
                referred_by=referred_by,
                referral_code=ref_code,
                referral_token=ref_token,
            )
            user.set_password(password)
            user.save()
            return user

        seeded_users = {}

        for plan in AREA_SEED_PLAN:
            area = areas.get(plan['area'])
            if not area:
                self.stdout.write(self.style.WARNING(f'  Area "{plan["area"]}" not found — skipping'))
                continue

            self.stdout.write(f'\n  Area: {area.name}')
            leader_user = None
            members = []
            beneficiaries = []

            for i in range(plan['leader_count']):
                ld = make_seed_spec(area.name, 'leader', i + 1)
                leader_user = make_user(
                    email=ld['email'], mobile=ld['mobile'],
                    full_name=ld['full_name'], role='leader',
                    area=area, gender=ld['gender'],
                )
                self.stdout.write(f'    Leader:      {leader_user.full_name}')
                self._ensure_leader_profile(leader_user)

            for i in range(plan['member_count']):
                md = make_seed_spec(area.name, 'member', i + 1)
                mem = make_user(
                    email=md['email'], mobile=md['mobile'],
                    full_name=md['full_name'], role='member',
                    area=area, gender=md['gender'],
                    referred_by=leader_user,
                )
                members.append(mem)
                self.stdout.write(f'    Member:      {mem.full_name}')

            for i in range(plan['beneficiary_count']):
                bd = make_seed_spec(area.name, 'beneficiary', i + 1)
                ben = make_user(
                    email=bd['email'], mobile=bd['mobile'],
                    full_name=bd['full_name'], role='beneficiary',
                    area=area, gender=bd['gender'],
                    referred_by=leader_user,
                )
                beneficiaries.append(ben)
                self.stdout.write(f'    Beneficiary: {ben.full_name}')

            seeded_users[area.name] = {
                'leader': leader_user,
                'members': members,
                'beneficiaries': beneficiaries,
            }

        self.stdout.write(self.style.SUCCESS('\nUsers seed complete.'))

    def _ensure_leader_profile(self, leader_user):
        from hierarchy.models import LeaderLevel, LeaderProfile
        level_1 = LeaderLevel.objects.order_by('level_order').first()
        if not level_1:
            return  # hierarchy not seeded yet — setup_hierarchy will backfill this
        LeaderProfile.objects.get_or_create(
            user=leader_user,
            defaults={
                'leader_level': level_1,
                'personal_stars': leader_user.star_count,
                'personal_tickets_rated': leader_user.tickets_rated,
                'is_active': True,
            },
        )
