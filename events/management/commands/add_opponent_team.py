"""
Adds one filled-in rival team into the SAME event as the team you give it —
so the "Choose Opponent Team" / Challenge page for that team actually has
something to show instead of "0 teams available to challenge".

Usage:
    python manage.py add_opponent_team --team 5

Pass the team's numeric ID — e.g. if you're on
    localhost:3001/app/events/teams/5/challenge
that's --team 5. Safe to re-run (uses get_or_create).
"""

import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.models import User
from events.models import Team, TeamMember


class Command(BaseCommand):
    help = 'Add one rival team into the same event as an existing team, so its Challenge page has an opponent.'

    def add_arguments(self, parser):
        parser.add_argument('--team', required=True, type=int, help='Numeric team ID (from the URL, e.g. teams/5/challenge -> --team 5).')
        parser.add_argument('--name', default=None, help='Name for the new rival team (default: auto-generated).')

    def handle(self, *args, **options):
        try:
            team = Team.objects.select_related('event').get(pk=options['team'])
        except Team.DoesNotExist:
            raise CommandError(f'No team with id={options["team"]} exists. Check the URL for the correct team ID.')

        event = team.event
        stamp = timezone.now().strftime('%H%M%S')
        rival_name = options['name'] or f'Opponents {stamp}'

        if Team.objects.filter(event=event, name=rival_name).exists():
            rival_name = f'{rival_name}-2'

        leader = self._get_or_create_user(
            f'seed.opponent.{team.id}.{stamp}@v2l.local', f'90000{team.id}{stamp[-3:]}', f'Opponent Captain {team.id}',
        )
        rival = Team.objects.create(
            event=event, name=rival_name, team_leader=leader,
            wins=1, losses=0, contact_number=leader.mobile, email=leader.email,
        )

        squad_size = min(4, rival.max_members)
        for i in range(squad_size):
            member = leader if i == 0 else self._get_or_create_user(
                f'seed.opponent.{team.id}.{stamp}.p{i}@v2l.local', f'90000{team.id}{stamp[-2:]}{i}', f'Opponent Player {i}',
            )
            TeamMember.objects.get_or_create(
                team=rival, user=member, defaults={'position': 'Captain' if member == leader else 'Player'},
            )

        self.stdout.write(self.style.SUCCESS(
            f'Created team #{rival.id} "{rival.name}" ({rival.members.count()}/{rival.max_members} players) '
            f'in event #{event.id} "{event.name}" — same event as team #{team.id} "{team.name}".'
        ))
        self.stdout.write(f'Reload the Challenge page for team #{team.id} and "{rival.name}" should now appear as a card.')

    def _get_or_create_user(self, email, mobile, full_name, role=User.LEADER):
        user, _ = User.objects.get_or_create(
            email=email, defaults={'mobile': mobile, 'full_name': full_name, 'role': role, 'is_active': True},
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        return user
