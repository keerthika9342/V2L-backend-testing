"""
Seeds default NavbarPermission rows (tab visibility per role) — split out
from seed_data.py's _seed_navbar_permissions(). Same data, same logic.

Place at: referrals/management/commands/seed_navbar.py
(create empty __init__.py files in referrals/management/ and
 referrals/management/commands/ if they don't already exist)

Usage:
    python manage.py seed_navbar
"""
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Seed default NavbarPermission rows for leader / member / beneficiary'

    @transaction.atomic
    def handle(self, *args, **options):
        from referrals.models import NavbarPermission

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== Seeding Navbar Permissions ===\n'))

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

        self.stdout.write(self.style.SUCCESS(f'Navbar permissions seed complete — created {count} row(s).'))
