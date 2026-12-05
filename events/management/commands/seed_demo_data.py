"""
Seeds realistic demo data for the Events/Tournaments/Teams/Matches feature,
so the Past / Present / Upcoming Rankings sections, Match Schedule, and the
admin Challenge Approvals tab all have something to show.

Usage:
    python manage.py seed_demo_data
    python manage.py seed_demo_data --reset   # wipes previously-seeded demo data first

Safe to re-run: uses get_or_create keyed off unique fields, and --reset only
deletes rows created by this command (tagged via a distinctive email/name
prefix), never your own real data.
"""

import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from events.models import ChallengeRequest, Event, Match, Team, TeamMember, Tournament

DEMO_PREFIX = 'seed.'  # every demo user's email starts with this — makes --reset safe


class Command(BaseCommand):
    help = 'Seed demo Events, Tournaments, Teams, Matches, and Challenges.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset', action='store_true',
            help='Delete previously-seeded demo data (users whose email starts with "seed.") before creating fresh data.',
        )

    def handle(self, *args, **options):
        if options['reset']:
            self._reset()

        admin = self._get_or_create_user(
            email=f'{DEMO_PREFIX}admin@v2l.local', mobile='9000000001',
            full_name='Seed Admin', role=User.ADMIN, is_staff=True,
        )
        leaders = [
            self._get_or_create_user(f'{DEMO_PREFIX}leader1@v2l.local', '9000000010', 'Seed Leader One', User.LEADER),
            self._get_or_create_user(f'{DEMO_PREFIX}leader2@v2l.local', '9000000011', 'Seed Leader Two', User.LEADER),
            self._get_or_create_user(f'{DEMO_PREFIX}leader3@v2l.local', '9000000012', 'Seed Leader Three', User.LEADER),
            self._get_or_create_user(f'{DEMO_PREFIX}leader4@v2l.local', '9000000013', 'Seed Leader Four', User.LEADER),
        ]
        extra_players = [
            self._get_or_create_user(f'{DEMO_PREFIX}player{i}@v2l.local', f'90000001{20+i}', f'Seed Player {i}', User.MEMBER)
            for i in range(1, 9)
        ]

        today = timezone.localdate()

        # ── Event 1: known sport (Cricket -> 13-player squads) ─────────────
        event1 = self._get_or_create_event(
            name='Seed Chromepet Premier League', event_type='Cricket', venue='Chromepet Ground',
            admin=admin, max_teams=8,
        )
        self._make_tournament(event1, 'SPL — Group Stage', today - datetime.timedelta(days=14), '09:00', 'Chromepet Ground',
                               today - datetime.timedelta(days=30), today - datetime.timedelta(days=16))
        self._make_tournament(event1, 'SPL — Semi Finals', today, '16:00', 'Chromepet Ground',
                               today - datetime.timedelta(days=15), today - datetime.timedelta(days=1))
        self._make_tournament(event1, 'SPL — Finals', today + datetime.timedelta(days=10), '18:00', 'Chromepet Stadium',
                               today, today + datetime.timedelta(days=8))

        team1a = self._make_team(event1, 'Chromepet Kings', leaders[0], wins=4, losses=1)
        team1b = self._make_team(event1, 'Anna Nagar Titans', leaders[1], wins=2, losses=3)
        self._fill_squad(team1a, [leaders[0]] + extra_players[:6], captain_position='Captain')
        self._fill_squad(team1b, [leaders[1]] + extra_players[3:8], captain_position='Captain')

        # ── Event 2: free-text sport (falls back to 15-player squads) ──────
        event2 = self._get_or_create_event(
            name='Seed Street Football Cup', event_type='street football', venue='TBD',
            admin=admin, max_teams=6,
        )
        self._make_tournament(event2, 'Street Cup — Opener', today + datetime.timedelta(days=5), '17:30', 'Community Turf',
                               today, today + datetime.timedelta(days=3))

        team2a = self._make_team(event2, 'Boyzz', leaders[2], wins=0, losses=0)
        team2b = self._make_team(event2, 'Velachery Warriors', leaders[3], wins=1, losses=0)
        self._fill_squad(team2a, [leaders[2]] + extra_players[:4], captain_position='Captain')
        self._fill_squad(team2b, [leaders[3]] + extra_players[2:6], captain_position='Captain')

        # ── Challenges — one of each state, so Admin > Challenge Approvals
        # has something in every tab ─────────────────────────────────────
        self._make_challenge(event1, team1a, team1b, ChallengeRequest.STATUS_APPROVED, ChallengeRequest.OPPONENT_ACCEPTED, admin=admin)
        self._make_challenge(event2, team2a, team2b, ChallengeRequest.STATUS_PENDING, ChallengeRequest.OPPONENT_ACCEPTED)
        self._make_challenge(event1, team1b, team1a, ChallengeRequest.STATUS_PENDING, ChallengeRequest.OPPONENT_PENDING)

        # ── A couple of explicit matches (Match Schedule section) ──────────
        Match.objects.get_or_create(
            event=event1, team_a=team1a, team_b=team1b,
            defaults={'date': today - datetime.timedelta(days=2), 'time': datetime.time(16, 0),
                      'venue': 'Chromepet Ground', 'status': Match.STATUS_COMPLETED,
                      'team_a_score': 178, 'team_b_score': 162},
        )
        Match.objects.get_or_create(
            event=event2, team_a=team2a, team_b=team2b,
            defaults={'date': today + datetime.timedelta(days=5), 'time': datetime.time(17, 30),
                      'venue': 'Community Turf', 'status': Match.STATUS_SCHEDULED},
        )

        self.stdout.write(self.style.SUCCESS(
            f'Seeded 2 events, 4 tournaments, 4 teams, {len(leaders)} leaders, '
            f'{len(extra_players)} extra players, 3 challenges, 2 matches.'
        ))
        self.stdout.write(f'Event IDs: {event1.id} (Cricket), {event2.id} (street football)')

    # ── helpers ──────────────────────────────────────────────────────────

    def _get_or_create_user(self, email, mobile, full_name, role, is_staff=False):
        user, _ = User.objects.get_or_create(
            email=email,
            defaults={'mobile': mobile, 'full_name': full_name, 'role': role, 'is_staff': is_staff, 'is_active': True},
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        return user

    def _get_or_create_event(self, name, event_type, venue, admin, max_teams):
        today = timezone.localdate()
        event, _ = Event.objects.get_or_create(
            name=name,
            defaults={
                'event_type': event_type, 'event_date': today, 'event_time': datetime.time(9, 0),
                'venue': venue, 'description': f'Seed demo event for {name}.',
                'registration_start_date': today - datetime.timedelta(days=20),
                'registration_end_date': today + datetime.timedelta(days=20),
                'max_teams': max_teams, 'max_participants': max_teams * 15,
                'status': Event.STATUS_OPEN, 'created_by': admin,
            },
        )
        return event

    def _make_tournament(self, event, name, date, time_str, venue, reg_open, reg_close):
        hh, mm = [int(x) for x in time_str.split(':')]
        Tournament.objects.get_or_create(
            event=event, name=name,
            defaults={
                'date': date, 'time': datetime.time(hh, mm), 'venue': venue,
                'registration_open_date': reg_open, 'registration_close_date': reg_close,
                'max_teams': 8, 'description': f'Seed tournament: {name}.',
            },
        )

    def _make_team(self, event, name, leader, wins, losses):
        team, created = Team.objects.get_or_create(
            event=event, name=name,
            defaults={'team_leader': leader, 'wins': wins, 'losses': losses,
                      'contact_number': leader.mobile, 'email': leader.email},
        )
        if not created:
            team.wins, team.losses = wins, losses
            team.save(update_fields=['wins', 'losses'])
        return team

    def _fill_squad(self, team, users, captain_position='Captain'):
        cap = team.max_members
        for i, u in enumerate(users[:cap]):
            TeamMember.objects.get_or_create(
                team=team, user=u,
                defaults={'position': captain_position if u == team.team_leader else 'Player'},
            )

    def _make_challenge(self, event, challenger, opponent, status, opponent_status, admin=None):
        ChallengeRequest.objects.get_or_create(
            event=event, challenger_team=challenger, opponent_team=opponent,
            defaults={
                'team_leader': challenger.team_leader, 'message': 'Seed demo challenge — good luck!',
                'status': status, 'opponent_status': opponent_status,
                'opponent_responded_at': timezone.now() if opponent_status != ChallengeRequest.OPPONENT_PENDING else None,
                'decided_by': admin if status != ChallengeRequest.STATUS_PENDING else None,
            },
        )

    def _reset(self):
        deleted, _ = User.objects.filter(email__startswith=DEMO_PREFIX).delete()
        Event.objects.filter(name__startswith='Seed ').delete()
        self.stdout.write(self.style.WARNING(f'Reset: removed {deleted} previously-seeded rows (cascades cleaned up teams/tournaments/etc).'))
