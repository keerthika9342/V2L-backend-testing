"""
Forcefully adds a Past tournament, a Present (today) tournament, an
Upcoming tournament, a rival team, and a completed match to EVERY event in
the database — every single time you run it, no "already exists, skipping"
logic to second-guess. Each tournament gets a unique timestamped name so
nothing is silently skipped.

Usage:
    python manage.py force_seed_all_rankings

Run it, then immediately hard-refresh the page (Cmd+Shift+R / Ctrl+Shift+R)
to bypass any cached bundle. If Past/Present/Upcoming Rankings are STILL
empty after that, the terminal output from this command (paste it back to
me) will tell us exactly what happened — it prints every single row it
creates, with real database IDs.
"""

import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from events.models import Event, Match, Team, TeamMember, Tournament


class Command(BaseCommand):
    help = 'Unconditionally add past/present/upcoming tournaments + a rival team + a match to every event.'

    def handle(self, *args, **options):
        events = list(Event.objects.all())
        self.stdout.write(f'Found {len(events)} event(s) in the database.')

        if not events:
            self.stdout.write(self.style.ERROR(
                'There are ZERO events in your database. This command adds tournaments/teams TO '
                'existing events — it cannot create rankings for events that do not exist yet. '
                'Create at least one event first (Admin > Events > Create Event), then re-run this.'
            ))
            return

        admin = self._get_or_create_user('seed.admin@v2l.local', '9000000001', 'Seed Admin', User.ADMIN, is_staff=True)
        today = timezone.localdate()
        stamp = timezone.now().strftime('%H%M%S')  # guarantees a unique name every run

        for event in events:
            self.stdout.write(f'\n── Event #{event.id}: "{event.name}" ──')

            past = Tournament.objects.create(
                event=event, name=f'Past Round {stamp}',
                date=today - datetime.timedelta(days=14), time=datetime.time(9, 0),
                venue=event.venue or 'TBD',
                registration_open_date=today - datetime.timedelta(days=30),
                registration_close_date=today - datetime.timedelta(days=16),
                max_teams=event.max_teams, description='Force-seeded past tournament.',
            )
            self.stdout.write(self.style.SUCCESS(f'  + Tournament #{past.id} "{past.name}" — date {past.date} (PAST)'))

            present = Tournament.objects.create(
                event=event, name=f'Today Round {stamp}',
                date=today, time=datetime.time(16, 0), venue=event.venue or 'TBD',
                registration_open_date=today - datetime.timedelta(days=15),
                registration_close_date=today - datetime.timedelta(days=1),
                max_teams=event.max_teams, description='Force-seeded present-day tournament.',
            )
            self.stdout.write(self.style.SUCCESS(f'  + Tournament #{present.id} "{present.name}" — date {present.date} (PRESENT)'))

            upcoming = Tournament.objects.create(
                event=event, name=f'Upcoming Round {stamp}',
                date=today + datetime.timedelta(days=10), time=datetime.time(18, 0), venue=event.venue or 'TBD',
                registration_open_date=today, registration_close_date=today + datetime.timedelta(days=8),
                max_teams=event.max_teams, description='Force-seeded upcoming tournament.',
            )
            self.stdout.write(self.style.SUCCESS(f'  + Tournament #{upcoming.id} "{upcoming.name}" — date {upcoming.date} (UPCOMING)'))

            rival_leader = self._get_or_create_user(
                f'seed.rival{event.id}.{stamp}@v2l.local', f'90000{event.id}{stamp[-3:]}', f'Rival Leader {event.id}', User.LEADER,
            )
            rival = Team.objects.create(
                event=event, name=f'Rival Squad {stamp}', team_leader=rival_leader,
                wins=1, losses=1, contact_number=rival_leader.mobile, email=rival_leader.email,
            )
            TeamMember.objects.create(team=rival, user=rival_leader, position='Captain')
            self.stdout.write(self.style.SUCCESS(f'  + Team #{rival.id} "{rival.name}"'))

            existing_team = event.teams.exclude(id=rival.id).first()
            if existing_team:
                match = Match.objects.create(
                    event=event, team_a=existing_team, team_b=rival,
                    date=today - datetime.timedelta(days=3), time=datetime.time(15, 0),
                    venue=event.venue or 'TBD', status=Match.STATUS_COMPLETED,
                    team_a_score=150, team_b_score=138,
                )
                self.stdout.write(self.style.SUCCESS(f'  + Match #{match.id}: {existing_team.name} vs {rival.name} (completed)'))
            else:
                self.stdout.write('  (no other team existed yet to schedule a match against)')

        self.stdout.write(self.style.SUCCESS(
            f'\nDone. Added 3 tournaments + 1 team to all {len(events)} event(s). '
            'Now hard-refresh the page in your browser.'
        ))

    def _get_or_create_user(self, email, mobile, full_name, role=User.MEMBER, is_staff=False):
        user, _ = User.objects.get_or_create(
            email=email, defaults={'mobile': mobile, 'full_name': full_name, 'role': role, 'is_staff': is_staff, 'is_active': True},
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        return user
