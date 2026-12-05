"""
Seeds 3 sample tickets in different states — split out from seed_data.py's
_seed_tickets(). Same sample data, same logic, but looks up the users and
services it needs from the database directly (via seed_users.py's naming
convention) instead of receiving them as arguments, since this now runs
as an independent command.

Place at: tickets/management/commands/seed_tickets.py

Run after seed_geo, seed_services, and seed_users (needs all three).

Usage:
    python manage.py seed_tickets
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from datetime import timedelta


class Command(BaseCommand):
    help = 'Seed 3 sample tickets (in_progress, pending_member, resolved)'

    @transaction.atomic
    def handle(self, *args, **options):
        from tickets.models import Ticket
        from accounts.models import User
        from geo.models import Area
        from services.models import Service

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== Seeding Tickets ===\n'))

        if Ticket.objects.exists():
            self.stdout.write('  Tickets already exist — skipping')
            return

        try:
            road_svc  = Service.objects.get(department__code='01', code='01')
            light_svc = Service.objects.get(department__code='01', code='02')
            park_svc  = Service.objects.get(department__code='02', code='01')
        except Service.DoesNotExist:
            self.stdout.write(self.style.WARNING(
                '  Required services not found — run `python manage.py seed_services` first.'
            ))
            return

        def area_users(area_name):
            """Reconstructs the same {leader, members, beneficiaries} shape
            seed_users.py builds, by querying on its email-naming convention."""
            area = Area.objects.filter(name=area_name).first()
            if not area:
                return None
            key = ''.join(ch for ch in area_name.lower() if ch.isalnum())
            return {
                'area': area,
                'leader': User.objects.filter(email=f'leader.{key}.1@v2l.local').first(),
                'members': list(User.objects.filter(email__startswith=f'member.{key}.').order_by('email')),
                'beneficiaries': list(User.objects.filter(email__startswith=f'beneficiary.{key}.').order_by('email')),
            }

        tickets_data = [
            {
                'title': 'Pothole on Main Road',
                'description': 'Large pothole near Anna Nagar roundabout causing accidents.',
                'service': road_svc,
                'area_name': 'Anna Nagar',
                'status': Ticket.STATUS_IN_PROGRESS,
            },
            {
                'title': 'Street Light Not Working',
                'description': '3 street lights on Velachery Main Road have been off for a week.',
                'service': light_svc,
                'area_name': 'Velachery',
                'status': Ticket.STATUS_PENDING_MEMBER,
            },
            {
                'title': 'Park Garbage Overflow',
                'description': 'T Nagar park garbage bin overflowing for 3 days.',
                'service': park_svc,
                'area_name': 'T Nagar',
                'status': Ticket.STATUS_RESOLVED,
            },
        ]

        for td in tickets_data:
            bucket = area_users(td['area_name'])
            if not bucket or not bucket['beneficiaries']:
                self.stdout.write(self.style.WARNING(
                    f"  Skipping '{td['title']}' — run `python manage.py seed_users` first."
                ))
                continue

            raised_by = bucket['beneficiaries'][0]
            leader = bucket['leader']
            member = bucket['members'][0] if bucket['members'] else None

            now = timezone.now()
            t = Ticket(
                title=td['title'],
                description=td['description'],
                service=td['service'],
                area=bucket['area'],
                raised_by=raised_by,
                raiser_role='beneficiary',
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
            self.stdout.write(f'  Ticket [{t.status}]: {t.title}')

        self.stdout.write(self.style.SUCCESS('Tickets seed complete.'))
