"""
Backfills demo data across EVERY event in the database — not just one — so
every Event Detail page has something in Past Rankings, Present Rankings,
Upcoming Rankings, Team Rankings, and Match Schedule.

For each existing event, this command only fills in what's MISSING:
  - If it has no tournament dated before today  -> adds one Past tournament.
  - If it has no tournament dated today          -> adds one Present tournament.
  - If it has no tournament dated after today    -> adds one Upcoming tournament.
  - If it has fewer than 2 teams                 -> adds a filled-in rival team.
  - If it has 2+ teams but zero matches          -> adds one completed match.

If your database has NO events at all yet, it also creates two brand-new
demo events first (same as `seed_demo_data`), so there's always something
to look at.

Usage:
    python manage.py backfill_all_event_rankings
    python manage.py backfill_all_event_rankings --reset-demo   # also wipes prior demo users/teams first

Safe to re-run repeatedly — every step uses get_or_create / existence
checks, so running it twice never duplicates data.
"""

import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from events.models import ChallengeRequest, Event, Match, Team, TeamMember, Tournament

DEMO_PREFIX = 'seed.'


class Command(BaseCommand):
    help = 'Backfill Past/Present/Upcoming tournaments, a rival team, and a match for every event.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset-demo', action='store_true',
            help='Delete previously-seeded demo users (email starting with "seed.") before backfilling.',
        )

    def handle(self, *args, **options):
        if options['reset_demo']:
            deleted, _ = User.objects.filter(email__startswith=DEMO_PREFIX).delete()
            self.stdout.write(self.style.WARNING(f'Removed {deleted} previously-seeded demo rows.'))

        admin = self._get_or_create_user(f'{DEMO_PREFIX}admin@v2l.local', '9000000001', 'Seed Admin', User.ADMIN, is_staff=True)

        if not Event.objects.exists():
            self.stdout.write('No events found — creating two starter demo events first.')
            self._seed_starter_events(admin)

        today = timezone.localdate()
        events = Event.objects.all()
        summary = []

        for event in events:
            added = []

            if not event.tournaments.filter(date__lt=today).exists():
                self._make_tournament(event, f'{event.name} — Past Round', today - datetime.timedelta(days=14),
                                       datetime.time(9, 0), event.venue or 'TBD',
                                       today - datetime.timedelta(days=30), today - datetime.timedelta(days=16))
                added.append('past tournament')

            if not event.tournaments.filter(date=today).exists():
                self._make_tournament(event, f'{event.name} — Today', today,
                                       datetime.time(16, 0), event.venue or 'TBD',
                                       today - datetime.timedelta(days=15), today - datetime.timedelta(days=1))
                added.append('present tournament')

            if not event.tournaments.filter(date__gt=today).exists():
                self._make_tournament(event, f'{event.name} — Upcoming Round', today + datetime.timedelta(days=10),
                                       datetime.time(18, 0), event.venue or 'TBD',
                                       today, today + datetime.timedelta(days=8))
                added.append('upcoming tournament')

            if event.teams.count() < 2:
                rival = self._add_rival_team(event, index=event.id)
                added.append(f'rival team "{rival.name}"')

            if event.teams.count() >= 2 and not event.matches.exists():
                team_a, team_b = list(event.teams.all()[:2])
                Match.objects.get_or_create(
                    event=event, team_a=team_a, team_b=team_b,
                    defaults={'date': today - datetime.timedelta(days=3), 'time': datetime.time(15, 0),
                              'venue': event.venue or 'TBD', 'status': Match.STATUS_COMPLETED,
                              'team_a_score': 150, 'team_b_score': 138},
                )
                added.append('completed match')

            summary.append(f'  Event #{event.id} "{event.name}": {", ".join(added) if added else "already complete, nothing added"}')

        self.stdout.write(self.style.SUCCESS(f'Backfilled {events.count()} event(s):'))
        for line in summary:
            self.stdout.write(line)

    # ── helpers ──────────────────────────────────────────────────────────

    def _get_or_create_user(self, email, mobile, full_name, role=User.MEMBER, is_staff=False):
        user, _ = User.objects.get_or_create(
            email=email, defaults={'mobile': mobile, 'full_name': full_name, 'role': role, 'is_staff': is_staff, 'is_active': True},
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        return user

    def _make_tournament(self, event, name, date, time, venue, reg_open, reg_close):
        Tournament.objects.get_or_create(
            event=event, name=name,
            defaults={'date': date, 'time': time, 'venue': venue,
                      'registration_open_date': reg_open, 'registration_close_date': reg_close,
                      'max_teams': event.max_teams, 'description': f'Backfilled demo tournament for {event.name}.'},
        )

    def _add_rival_team(self, event, index):
        leader = self._get_or_create_user(
            f'{DEMO_PREFIX}rival{index}.leader@v2l.local', f'90000{10000+index}', f'Rival Leader {index}', User.LEADER,
        )
        team_name = f'Rival Squad {index}'
        team, _ = Team.objects.get_or_create(
            event=event, name=team_name,
            defaults={'team_leader': leader, 'wins': 1, 'losses': 1,
                      'contact_number': leader.mobile, 'email': leader.email},
        )
        squad_size = min(5, team.max_members)
        for i in range(squad_size):
            member = leader if i == 0 else self._get_or_create_user(
                f'{DEMO_PREFIX}rival{index}.player{i}@v2l.local', f'90000{20000+index*10+i}', f'Rival Player {index}-{i}',
            )
            TeamMember.objects.get_or_create(
                team=team, user=member, defaults={'position': 'Captain' if member == leader else 'Player'},
            )
        return team

    def _seed_starter_events(self, admin):
        today = timezone.localdate()
        Event.objects.get_or_create(
            name='Seed Chromepet Premier League',
            defaults={'event_type': 'Cricket', 'event_date': today, 'event_time': datetime.time(9, 0),
                      'venue': 'Chromepet Ground', 'description': 'Starter demo event.',
                      'registration_start_date': today - datetime.timedelta(days=20),
                      'registration_end_date': today + datetime.timedelta(days=20),
                      'max_teams': 8, 'max_participants': 120, 'status': Event.STATUS_OPEN, 'created_by': admin},
        )
        Event.objects.get_or_create(
            name='Seed Street Football Cup',
            defaults={'event_type': 'street football', 'event_date': today, 'event_time': datetime.time(9, 0),
                      'venue': 'Community Turf', 'description': 'Starter demo event.',
                      'registration_start_date': today - datetime.timedelta(days=20),
                      'registration_end_date': today + datetime.timedelta(days=20),
                      'max_teams': 6, 'max_participants': 90, 'status': Event.STATUS_OPEN, 'created_by': admin},
        )
