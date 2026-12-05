"""
Seeds Departments and Services — split out from seed_data.py's
_seed_services(). Same General services as before, plus a couple of
Self-scoped services (added since seed_data.py predates the `scope` field)
so both ticket-raising flows have something to choose from.

Place at: services/management/commands/seed_services.py

Run after seed_geo (not a hard dependency, but geo is the natural first step).

Usage:
    python manage.py seed_services
"""
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Seed Departments and Services (General + Self scoped)'

    @transaction.atomic
    def handle(self, *args, **options):
        from services.models import Department, Service

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== Seeding Services ===\n'))

        # ── General services — community/public problems, anyone can claim ──
        dept_data = [
            {
                'name': 'Public Works',
                'code': '01',
                'description': 'Roads, drainage, street lighting',
                'services': [
                    {'name': 'Road Repair',      'code': '01', 'sla_days': 7, 'scope': Service.SCOPE_GENERAL},
                    {'name': 'Street Lighting',  'code': '02', 'sla_days': 3, 'scope': Service.SCOPE_GENERAL},
                    {'name': 'Drainage Repair',  'code': '03', 'sla_days': 5, 'scope': Service.SCOPE_GENERAL},
                    {'name': 'Certificate Help', 'code': '10', 'sla_days': 3, 'scope': Service.SCOPE_SELF},
                    {'name': 'Personal Dispute Assistance', 'code': '11', 'sla_days': 4, 'scope': Service.SCOPE_SELF},
                ],
            },
            {
                'name': 'Parks & Sanitation',
                'code': '02',
                'description': 'Parks, waste management, cleanliness',
                'services': [
                    {'name': 'Park Cleanup',     'code': '01', 'sla_days': 2, 'scope': Service.SCOPE_GENERAL},
                    {'name': 'Garbage Removal',  'code': '02', 'sla_days': 1, 'scope': Service.SCOPE_GENERAL},
                ],
            },
            {
                'name': 'Water Supply',
                'code': '03',
                'description': 'Water pipe repairs, water shortage',
                'services': [
                    {'name': 'Pipe Leak Repair', 'code': '01', 'sla_days': 4, 'scope': Service.SCOPE_GENERAL},
                ],
            },
        ]

        for dd in dept_data:
            dept, _ = Department.objects.get_or_create(
                code=dd['code'],
                defaults={
                    'name': dd['name'],
                    'description': dd['description'],
                    'is_active': True,
                },
            )
            self.stdout.write(f'  Department: {dept.name}')
            for sd in dd['services']:
                svc, _ = Service.objects.get_or_create(
                    department=dept, code=sd['code'],
                    defaults={
                        'name': sd['name'],
                        'sla_days': sd['sla_days'],
                        'scope': sd['scope'],
                        'is_active': True,
                    },
                )
                self.stdout.write(f'    └ Service: {svc.name} ({svc.scope}, SLA {svc.sla_days}d)')

        self.stdout.write(self.style.SUCCESS('Services seed complete.'))
