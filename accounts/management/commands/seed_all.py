"""
Runs every seeder in the correct order — the "just get me a working
database" command. Equivalent to running each of these by hand:

    seed_geo → seed_admin → seed_services → seed_users →
    setup_hierarchy → seed_navbar → seed_tickets → seed_esevai → seed_work_org

Every individual command is safe to re-run (get_or_create everywhere), so
this whole chain is too.

Place at: accounts/management/commands/seed_all.py

Usage:
    python manage.py seed_all
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand


# (app_label, command_name) — order matters, each step depends on the ones before it
SEED_CHAIN = [
    ('geo', 'seed_geo'),
    ('accounts', 'seed_admin'),
    ('services', 'seed_services'),
    ('accounts', 'seed_users'),
    ('accounts', 'setup_hierarchy'),
    ('referrals', 'seed_navbar'),
    ('tickets', 'seed_tickets'),
    ('esevai', 'seed_esevai'),
    ('work_org', 'seed_work_org'),
]


class Command(BaseCommand):
    help = 'Runs every seed command in the correct order'

    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING(
            '\n########## Running full V2L seed chain ##########\n'
        ))

        for app_label, command_name in SEED_CHAIN:
            self.stdout.write(self.style.HTTP_INFO(f'\n--- {command_name} ({app_label}) ---'))
            try:
                call_command(command_name)
            except Exception as e:
                self.stdout.write(self.style.ERROR(
                    f'  {command_name} failed: {e}\n'
                    f'  Continuing with the rest of the chain — fix this and re-run '
                    f'the whole thing, it is safe to repeat.'
                ))

        self.stdout.write(self.style.SUCCESS(
            '\n########## Seed chain complete ##########\n'
            'Seed account passwords are not printed; use the configured seed credentials.\n'
        ))
