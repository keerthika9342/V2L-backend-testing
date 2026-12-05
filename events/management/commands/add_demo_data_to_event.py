"""
Adds a Past tournament, a Present (today) tournament, a second rival team,
and one completed match to an EXISTING event you already created — so you
can see all three Rankings sections populate right on that event, without
hunting through brand-new seeded events.

Usage:
    python manage.py add_demo_data_to_event --event 12
    python manage.py add_demo_data_to_event --event "csk"

Pass either the event's numeric ID (from the URL, e.g. /app/events/12) or
its exact name. Safe to re-run — uses get_or_create throughout.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.models import User
from events.models import Event, Match, Team, TeamMember, Tournament


class Command(BaseCommand):
    help = 'Add a past tournament, a present tournament, a rival team, and a match to an existing event.'

    def add_arguments(self, parser):
        parser.add_argument('--event', required=True, help='Event ID (number) or exact event name.')
        parser.add_argument('--rival-name', default='Rival XI', help='Name for the second team this creates (default: "Rival XI").')

    def handle(self, *args, **options):
        event = self._find_event(options['event'])
        today = timezone.localdate()

        # 1. Past tournament — dated two weeks ago, registration already closed.
        past, _ = Tournament.objects.get_or_create(
            event=event, name=f'{event.name} — Past Round',
            defaults={
                'date': today - datetime.timedelta(days=14), 'time': datetime.time(9, 0),
                'venue': event.venue or 'TBD',
                'registration_open_date': today - datetime.timedelta(days=30),
                'registration_close_date': today - datetime.timedelta(days=16),
                'max_teams': event.max_teams, 'description': 'Demo past tournament.',
            },
        )

        # 2. Present tournament — dated today.
        present, _ = Tournament.objects.get_or_create(
            event=event, name=f'{event.name} — Today',
            defaults={
                'date': today, 'time': datetime.time(16, 0), 'venue': event.venue or 'TBD',
                'registration_open_date': today - datetime.timedelta(days=15),
                'registration_close_date': today - datetime.timedelta(days=1),
                'max_teams': event.max_teams, 'description': 'Demo present-day tournament.',
            },
        )

        # 3. A rival team so Team Rankings/Match Schedule have more than one row.
        rival_leader = self._get_or_create_user(
            email='seed.rival.leader@v2l.local', mobile='9000009999', full_name='Rival Team Leader',
        )
        rival_team, _ = Team.objects.get_or_create(
            event=event, name=options['rival_name'],
            defaults={'team_leader': rival_leader, 'wins': 2, 'losses': 1,
                      'contact_number': rival_leader.mobile, 'email': rival_leader.email},
        )
        # Fill a few of the rival squad's slots so it doesn't show as empty.
        squad_size = min(5, rival_team.max_members)
        for i in range(squad_size):
            member = rival_leader if i == 0 else self._get_or_create_user(
                email=f'seed.rival.player{i}@v2l.local', mobile=f'900000{9990+i}', full_name=f'Rival Player {i}',
            )
            TeamMember.objects.get_or_create(
                team=rival_team, user=member,
                defaults={'position': 'Captain' if member == rival_leader else 'Player'},
            )

        # 4. A completed match against the first team already registered
        # for this event (if one exists), so Match Schedule shows something.
        existing_team = event.teams.exclude(id=rival_team.id).first()
        if existing_team:
            Match.objects.get_or_create(
                event=event, team_a=existing_team, team_b=rival_team,
                defaults={
                    'date': today - datetime.timedelta(days=3), 'time': datetime.time(15, 0),
                    'venue': event.venue or 'TBD', 'status': Match.STATUS_COMPLETED,
                    'team_a_score': 142, 'team_b_score': 138,
                },
            )

        self.stdout.write(self.style.SUCCESS(
            f'Added to "{event.name}" (id={event.id}): '
            f'past tournament "{past.name}", present tournament "{present.name}", '
            f'rival team "{rival_team.name}"' + (', and a completed match.' if existing_team else ' (no existing team found to schedule a match against).')
        ))

    def _find_event(self, value):
        if value.isdigit():
            try:
                return Event.objects.get(pk=int(value))
            except Event.DoesNotExist:
                raise CommandError(f'No event with id={value} exists.')
        try:
            return Event.objects.get(name=value)
        except Event.DoesNotExist:
            raise CommandError(f'No event named "{value}" exists. Pass its numeric ID instead (see the URL, e.g. /app/events/12 -> --event 12).')
        except Event.MultipleObjectsReturned:
            matches = Event.objects.filter(name=value).values_list('id', flat=True)
            raise CommandError(f'Multiple events are named "{value}" (ids: {list(matches)}). Pass the numeric ID instead.')

    def _get_or_create_user(self, email, mobile, full_name):
        user, _ = User.objects.get_or_create(
            email=email, defaults={'mobile': mobile, 'full_name': full_name, 'role': User.LEADER, 'is_active': True},
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        return user
