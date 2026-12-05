"""
V2L Complete Data Seed Command
================================
Copy this file to:
    V2L_backend/accounts/management/commands/seed_data.py

Then run:
    python manage.py seed_data

What it creates:
  - 1 Country  (India)
  - 1 State    (Tamil Nadu)
  - 1 District (Chennai)
  - 6 Areas    (Anna Nagar, Velachery, T Nagar, Adyar, Porur, Chromepet) — with lat/lng
  - 3 Departments + 6 Services
  - 1 Leader per area (except Adyar — left empty to show amber pin)
  - 2-3 Members per area
  - 3-5 Beneficiaries per area
  - 7 Leader Levels + permissions (calls setup_hierarchy internally)
  - NavbarPermission defaults for leader / member / beneficiary
  - 3 sample Tickets in various states

Set SEED_USER_PASSWORD before creating sample users.
"""

import hashlib

from decouple import config
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from datetime import timedelta


class Command(BaseCommand):
    help = 'Seed complete sample data for V2L (geo, users, services, tickets)'

    def handle(self, *args, **options):
        self.seed_password = config('SEED_USER_PASSWORD', default='')
        if not self.seed_password:
            raise CommandError('Set SEED_USER_PASSWORD before creating seeded accounts.')

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== V2L Data Seed ===\n'))
        # Each section runs independently — no outer rollback
        country  = self._seed_geo()
        depts    = self._seed_services()
        seeded_users = self._seed_users(country, depts)
        self._seed_hierarchy_levels()
        self._seed_navbar_permissions()
        self._seed_tickets(depts, seeded_users)
        self.stdout.write(self.style.SUCCESS('\n✅  Seed complete.\n'))

    # ─────────────────────────────────────────────────────────────────────────
    # GEO
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_geo(self):
        from geo.models import Country, State, District, Area

        country, _ = Country.objects.get_or_create(
            code='91',
            defaults={'name': 'India', 'is_active': True},
        )
        self.stdout.write(f'  [GEO] Country: {country.name}')

        state, _ = State.objects.get_or_create(
            country=country, code='33',
            defaults={'name': 'Tamil Nadu', 'is_active': True},
        )
        self.stdout.write(f'  [GEO] State:   {state.name}')

        district, _ = District.objects.get_or_create(
            state=state, code='001',
            defaults={'name': 'Chennai', 'is_active': True},
        )
        self.stdout.write(f'  [GEO] District: {district.name}')

        areas_data = [
            {'name': 'Anna Nagar',  'pin_code': '600040', 'lat': '13.085600', 'lng': '80.209300'},
            {'name': 'Velachery',   'pin_code': '600042', 'lat': '12.981600', 'lng': '80.220900'},
            {'name': 'T Nagar',     'pin_code': '600017', 'lat': '13.041600', 'lng': '80.233900'},
            {'name': 'Adyar',       'pin_code': '600020', 'lat': '13.001200', 'lng': '80.256500'},
            {'name': 'Porur',       'pin_code': '600116', 'lat': '13.037400', 'lng': '80.157200'},
            {'name': 'Chromepet',   'pin_code': '600044', 'lat': '12.951600', 'lng': '80.146200'},
        ]

        for ad in areas_data:
            area, created = Area.objects.get_or_create(
                district=district, pin_code=ad['pin_code'],
                defaults={
                    'name': ad['name'],
                    'lat':  ad['lat'],
                    'lng':  ad['lng'],
                    'is_active': True,
                },
            )
            # Always update lat/lng in case the area existed but had no coords
            if area.lat is None or area.lng is None:
                area.lat = ad['lat']
                area.lng = ad['lng']
                area.save(update_fields=['lat', 'lng'])
            self.stdout.write(f'  [GEO] Area: {area.name} ({area.pin_code})  lat={area.lat} lng={area.lng}')

        return country

    # ─────────────────────────────────────────────────────────────────────────
    # SERVICES
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_services(self):
        from services.models import Department, Service

        dept_data = [
            {
                'name': 'Public Works',
                'code': '01',
                'description': 'Roads, drainage, street lighting',
                'services': [
                    {'name': 'Road Repair',      'code': '01', 'sla_days': 7},
                    {'name': 'Street Lighting',  'code': '02', 'sla_days': 3},
                    {'name': 'Drainage Repair',  'code': '03', 'sla_days': 5},
                ],
            },
            {
                'name': 'Parks & Sanitation',
                'code': '02',
                'description': 'Parks, waste management, cleanliness',
                'services': [
                    {'name': 'Park Cleanup',     'code': '01', 'sla_days': 2},
                    {'name': 'Garbage Removal',  'code': '02', 'sla_days': 1},
                ],
            },
            {
                'name': 'Water Supply',
                'code': '03',
                'description': 'Water pipe repairs, water shortage',
                'services': [
                    {'name': 'Pipe Leak Repair', 'code': '01', 'sla_days': 4},
                ],
            },
        ]

        depts = {}
        for dd in dept_data:
            dept, _ = Department.objects.get_or_create(
                code=dd['code'],
                defaults={
                    'name': dd['name'],
                    'description': dd['description'],
                    'is_active': True,
                },
            )
            self.stdout.write(f'  [SVC] Department: {dept.name}')
            for sd in dd['services']:
                svc, _ = Service.objects.get_or_create(
                    department=dept, code=sd['code'],
                    defaults={
                        'name': sd['name'],
                        'sla_days': sd['sla_days'],
                        'is_active': True,
                    },
                )
                self.stdout.write(f'    └ Service: {svc.name} (SLA {svc.sla_days}d)')
            depts[dd['code']] = dept

        return depts

    # ─────────────────────────────────────────────────────────────────────────
    # USERS
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_users(self, country, depts):
        from geo.models import Area
        from accounts.models import User
        from referrals.utils import generate_referral_code

        areas = {a.name: a for a in Area.objects.all()}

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

        # ── Seed data per area ──────────────────────────────────────────────
        # Adyar intentionally has NO leader so it shows as amber on the map.
        area_seed_plan = [
            {'area': 'Anna Nagar', 'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
            {'area': 'Velachery',  'leader_count': 1, 'member_count': 3, 'beneficiary_count': 5},
            {'area': 'T Nagar',    'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
            {'area': 'Adyar',      'leader_count': 0, 'member_count': 0, 'beneficiary_count': 2},
            {'area': 'Porur',      'leader_count': 1, 'member_count': 2, 'beneficiary_count': 3},
            {'area': 'Chromepet',  'leader_count': 1, 'member_count': 1, 'beneficiary_count': 2},
        ]

        def make_user(email, mobile, full_name, role, area, gender='M', referred_by=None):
            """Create user if not exists; skip if email OR mobile already taken."""
            existing = (
                User.objects.filter(email=email).first()
                or User.objects.filter(mobile=mobile).first()
            )
            if existing:
                if existing.email == email and existing.role == role:
                    existing.set_password(self.seed_password)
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
            user.set_password(self.seed_password)
            user.save()
            return user

        seeded_users = {}

        for plan in area_seed_plan:
            area = areas.get(plan['area'])
            if not area:
                self.stdout.write(self.style.WARNING(f'  Area "{plan["area"]}" not found — skipping'))
                continue

            self.stdout.write(f'\n  [USERS] Area: {area.name}')
            leader_user = None
            members = []
            beneficiaries = []

            # Leader
            for i in range(plan['leader_count']):
                ld = make_seed_spec(area.name, 'leader', i + 1)
                leader_user = make_user(
                    email=ld['email'], mobile=ld['mobile'],
                    full_name=ld['full_name'], role='leader',
                    area=area, gender=ld['gender'],
                )
                self.stdout.write(f'    Leader:      {leader_user.full_name}')
                self._ensure_leader_profile(leader_user)

            # Members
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

            # Beneficiaries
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

        return seeded_users

    def _ensure_leader_profile(self, leader_user):
        from hierarchy.models import LeaderLevel, LeaderProfile
        level_1 = LeaderLevel.objects.order_by('level_order').first()
        if not level_1:
            return  # hierarchy not seeded yet — setup_hierarchy will handle it
        LeaderProfile.objects.get_or_create(
            user=leader_user,
            defaults={
                'leader_level': level_1,
                'personal_stars': leader_user.star_count,
                'personal_tickets_rated': leader_user.tickets_rated,
                'is_active': True,
            },
        )

    # ─────────────────────────────────────────────────────────────────────────
    # HIERARCHY LEVELS  (re-uses existing setup_hierarchy command logic)
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_hierarchy_levels(self):
        from hierarchy.models import LeaderLevel, LeaderLevelPermission, LeaderProfile
        from accounts.models import User

        if LeaderLevel.objects.exists():
            self.stdout.write('\n  [HIER] Leader levels already exist — skipping')
            # Still ensure all existing leaders have profiles
            level_1 = LeaderLevel.objects.order_by('level_order').first()
            for leader in User.objects.filter(role='leader'):
                LeaderProfile.objects.get_or_create(
                    user=leader,
                    defaults={'leader_level': level_1},
                )
            return

        self.stdout.write('\n  [HIER] Creating leader levels...')
        levels_data = [
            {'name': 'Street Leader',   'short_name': 'Street',   'level_order': 1, 'member_threshold': 7,  'color': '#6366f1'},
            {'name': 'Village Leader',  'short_name': 'Village',  'level_order': 2, 'member_threshold': 5,  'color': '#8b5cf6'},
            {'name': 'Taluk Leader',    'short_name': 'Taluk',    'level_order': 3, 'member_threshold': 5,  'color': '#f59e0b'},
            {'name': 'Zone Leader',     'short_name': 'Zone',     'level_order': 4, 'member_threshold': 4,  'color': '#f97316'},
            {'name': 'District Leader', 'short_name': 'District', 'level_order': 5, 'member_threshold': 3,  'color': '#ef4444'},
            {'name': 'State Leader',    'short_name': 'State',    'level_order': 6, 'member_threshold': 3,  'color': '#dc2626'},
            {'name': 'Country Leader',  'short_name': 'Country',  'level_order': 7, 'member_threshold': 2,  'color': '#16a34a'},
        ]

        created = []
        for ld in levels_data:
            level = LeaderLevel.objects.create(**ld)
            created.append(level)
            self.stdout.write(f'    {level.name}')

        for i, level in enumerate(created):
            if i + 1 < len(created):
                level.parent_level = created[i + 1]
                level.save(update_fields=['parent_level'])

        modules = ['tickets', 'members', 'referrals', 'services', 'notifications', 'profile', 'promotions', 'reports']
        for level in created:
            for module in modules:
                LeaderLevelPermission.objects.get_or_create(
                    leader_level=level, module=module,
                    defaults={
                        'can_view': True,
                        'can_create': module == 'tickets',
                        'can_edit': False,
                        'can_delete': False,
                        'can_reject': module == 'tickets',
                        'can_approve': module == 'promotions',
                    },
                )

        # Attach profiles to leaders
        level_1 = created[0]
        for leader in User.objects.filter(role='leader'):
            LeaderProfile.objects.get_or_create(
                user=leader,
                defaults={'leader_level': level_1},
            )

        self.stdout.write(self.style.SUCCESS('  [HIER] Done'))

    # ─────────────────────────────────────────────────────────────────────────
    # NAVBAR PERMISSIONS  (default tab visibility per role)
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_navbar_permissions(self):
        from referrals.models import NavbarPermission

        defaults = [
            # (role, tab_key, tab_label, can_view, can_create, can_edit, can_delete)
            ('leader',      'dashboard',      'Dashboard',       True,  False, False, False),
            ('leader',      'tickets',        'Tickets',         True,  True,  True,  False),
            ('leader',      'referrals',      'Referrals',       True,  False, False, False),
            ('leader',      'notifications',  'Notifications',   True,  False, False, False),
            ('leader',      'profile',        'Profile',         True,  False, True,  False),
            ('member',      'dashboard',      'Dashboard',       True,  False, False, False),
            ('member',      'tickets',        'Tickets',         True,  True,  False, False),
            ('member',      'referrals',      'Referrals',       True,  False, False, False),
            ('member',      'notifications',  'Notifications',   True,  False, False, False),
            ('member',      'profile',        'Profile',         True,  False, True,  False),
            ('beneficiary', 'dashboard',      'Dashboard',       True,  False, False, False),
            ('beneficiary', 'tickets',        'Tickets',         True,  True,  False, False),
            ('beneficiary', 'notifications',  'Notifications',   True,  False, False, False),
            ('beneficiary', 'profile',        'Profile',         True,  False, True,  False),
        ]

        count = 0
        for role, tab_key, tab_label, cv, cc, ce, cd in defaults:
            _, created = NavbarPermission.objects.get_or_create(
                role=role, tab_key=tab_key,
                defaults={
                    'tab_label': tab_label,
                    'can_view': cv,
                    'can_create': cc,
                    'can_edit': ce,
                    'can_delete': cd,
                },
            )
            if created:
                count += 1

        self.stdout.write(f'\n  [NAVBAR] Created {count} navbar permission(s)')

    # ─────────────────────────────────────────────────────────────────────────
    # SAMPLE TICKETS
    # ─────────────────────────────────────────────────────────────────────────
    def _seed_tickets(self, depts, seeded_users=None):
        from tickets.models import Ticket
        from accounts.models import User
        from geo.models import Area
        from services.models import Service

        if Ticket.objects.exists():
            self.stdout.write('\n  [TICKETS] Tickets already exist — skipping')
            return

        self.stdout.write('\n  [TICKETS] Creating sample tickets...')

        try:
            road_svc  = Service.objects.get(department__code='01', code='01')
            light_svc = Service.objects.get(department__code='01', code='02')
            park_svc  = Service.objects.get(department__code='02', code='01')
        except Service.DoesNotExist:
            self.stdout.write(self.style.WARNING('  [TICKETS] Services not found — skipping'))
            return

        anna = Area.objects.filter(name='Anna Nagar').first()
        velachery = Area.objects.filter(name='Velachery').first()
        tnagar = Area.objects.filter(name='T Nagar').first()

        def get_seed_user(area_name, role, index=0):
            if seeded_users and area_name in seeded_users:
                bucket = seeded_users[area_name]
                if role == 'leader':
                    return bucket.get('leader')
                if role == 'member':
                    return bucket.get('members', [None])[index] if index < len(bucket.get('members', [])) else None
                return bucket.get('beneficiaries', [None])[index] if index < len(bucket.get('beneficiaries', [])) else None
            return None

        tickets_data = [
            {
                'title': 'Pothole on Main Road',
                'description': 'Large pothole near Anna Nagar roundabout causing accidents.',
                'service': road_svc,
                'area': anna,
                'raised_by_role': 'beneficiary',
                'area_name': 'Anna Nagar',
                'leader_index': 0,
                'member_index': 0,
                'beneficiary_index': 0,
                'status': Ticket.STATUS_IN_PROGRESS,
            },
            {
                'title': 'Street Light Not Working',
                'description': '3 street lights on Velachery Main Road have been off for a week.',
                'service': light_svc,
                'area': velachery,
                'raised_by_role': 'beneficiary',
                'area_name': 'Velachery',
                'leader_index': 0,
                'member_index': 0,
                'beneficiary_index': 0,
                'status': Ticket.STATUS_PENDING_MEMBER,
            },
            {
                'title': 'Park Garbage Overflow',
                'description': 'T Nagar park garbage bin overflowing for 3 days.',
                'service': park_svc,
                'area': tnagar,
                'raised_by_role': 'beneficiary',
                'area_name': 'T Nagar',
                'leader_index': 0,
                'member_index': 0,
                'beneficiary_index': 0,
                'status': Ticket.STATUS_RESOLVED,
            },
        ]

        for td in tickets_data:
            raised_by = get_seed_user(td['area_name'], 'beneficiary', td['beneficiary_index'])
            leader    = get_seed_user(td['area_name'], 'leader', td['leader_index'])
            member    = get_seed_user(td['area_name'], 'member', td['member_index'])

            if not raised_by or not td['area']:
                continue

            now = timezone.now()
            t = Ticket(
                title=td['title'],
                description=td['description'],
                service=td['service'],
                area=td['area'],
                raised_by=raised_by,
                raiser_role=td['raised_by_role'],
                leader=leader,
                assigned_member=member,
                status=td['status'],
                published_at=now - timedelta(days=2),
            )
            if td['status'] in (Ticket.STATUS_IN_PROGRESS, Ticket.STATUS_RESOLVED):
                t.accepted_at = now - timedelta(days=1)
                t.sla_deadline = now + timedelta(days=td['service'].sla_days - 1)
            if td['status'] == Ticket.STATUS_RESOLVED:
                t.resolved_at = now
                t.resolution_note = 'Issue resolved successfully.'
                t.rating = 4
                t.rating_comment = 'Good work, thank you!'
                t.rated_at = now
                if member:
                    member.add_star_rating(4)

            t.save()
            self.stdout.write(f'    Ticket [{t.status}]: {t.title}')