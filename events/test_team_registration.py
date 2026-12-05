"""Team registration: Incomplete until 11 Players + 4 Substitutes are added AND the leader submits."""
import json
from rest_framework.test import APIClient
from django.test import TestCase

from accounts.models import User
from .models import Event, Team, TeamMember, REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES


class TeamRegistrationTests(TestCase):
    def setUp(self):
        org = User.objects.create_user(email='o@x.com', password='p', full_name='Org', mobile='9000000000', role='leader')
        self.event = Event.objects.create(
            name='Village Cricket', event_type='Cricket', event_date='2026-12-20', event_time='10:00:00', venue='Ground',
            description='d', registration_start_date='2026-01-01', registration_end_date='2026-12-30', max_teams=50,
            status=Event.STATUS_OPEN, created_by=org)
        self.leader = User.objects.create_user(email='l@x.com', password='p', full_name='Leader', mobile='9876543210', role='leader')
        self.c = APIClient(); self.c.force_authenticate(self.leader)
        self.n = 0

    def _team(self):
        r = self.c.post('/api/events/teams/', {'event': self.event.id, 'name': 'Reg XI', 'contact_number': '9876543210'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def _add(self, team_id, kind, count):
        for _ in range(count):
            self.n += 1
            u = User.objects.create_user(email=f'm{self.n}@x.com', password='p', full_name=f'M{self.n}', mobile=f'91234{self.n:05d}', role='beneficiary')
            r = self.c.post(f'/api/events/teams/{team_id}/add_members/',
                            {'members': json.dumps([{'user': u.id, 'member_type': kind, 'position': 'Batsman'}])}, format='multipart')
            self.assertIn(r.status_code, (200, 201), r.data)

    def test_new_team_is_incomplete_not_registered(self):
        d = self._team()
        self.assertEqual(d['registration_status'], 'incomplete')
        self.assertFalse(d['is_registered'])
        self.assertEqual(d['status'], 'incomplete')
        self.assertFalse(d['can_challenge'])
        self.assertEqual(d['registration_progress']['members_added'], 1)   # the leader
        self.assertEqual(d['registration_progress']['members_required'], 15)
        self.assertFalse(d['registration_progress']['can_submit'])

    def test_cannot_submit_until_all_15_added(self):
        d = self._team()
        self._add(d['id'], 'player', 5)
        r = self.c.post(f"/api/events/teams/{d['id']}/complete-registration/")
        self.assertEqual(r.status_code, 400)
        self.assertIn('5 more player', r.data['detail'])
        self.assertIn('4 more substitute', r.data['detail'])
        self.assertEqual(Team.objects.get(pk=d['id']).registration_status, 'incomplete')

    def test_full_squad_then_submit_registers(self):
        d = self._team()
        self._add(d['id'], 'player', REQUIRED_PLAYERS - 1)
        self._add(d['id'], 'substitute', REQUIRED_SUBSTITUTES)
        t = self.c.get(f"/api/events/teams/{d['id']}/").data
        self.assertTrue(t['registration_progress']['can_submit'])
        self.assertEqual(t['registration_status'], 'incomplete')   # still incomplete until SUBMITTED
        r = self.c.post(f"/api/events/teams/{d['id']}/complete-registration/")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['registration_status'], 'registered')
        self.assertTrue(r.data['is_registered'])
        self.assertIsNotNone(r.data['registered_at'])

    def test_only_leader_can_submit(self):
        d = self._team()
        other = APIClient(); other.force_authenticate(User.objects.create_user(email='z@x.com', password='p', full_name='Z', mobile='9111111111', role='leader'))
        self.assertEqual(other.post(f"/api/events/teams/{d['id']}/complete-registration/").status_code, 403)

    def test_incomplete_team_hidden_from_others_and_not_counted(self):
        d = self._team()
        other = APIClient(); other.force_authenticate(User.objects.create_user(email='z@x.com', password='p', full_name='Z', mobile='9111111111', role='leader'))
        self.assertEqual(len(other.get(f'/api/events/teams/?event={self.event.id}').data), 0)
        self.assertEqual(len(self.c.get(f'/api/events/teams/?event={self.event.id}').data), 1)   # leader still sees it
        ev = self.c.get(f'/api/events/events/{self.event.id}/').data
        self.assertEqual(ev['teams_count'], 0)

    def test_incomplete_team_cannot_join_tournament(self):
        d = self._team()
        team = Team.objects.get(pk=d['id'])
        from . import ladder
        with self.assertRaises(ladder.LadderError) as cm:
            from .models import TournamentSeries
            series = TournamentSeries.objects.create(event=self.event, name='T', ladder_enabled=True)
            ladder.join_ladder(series, team, self.leader)
        self.assertEqual(cm.exception.code, 'registration_incomplete')

    def test_manager_and_sponsors_stay_optional(self):
        d = self._team()
        self.assertEqual(d['manager']['is_team_leader'], True)
        self.assertEqual(d['sponsors'], [])

    def test_removing_a_member_reopens_unlocked_team(self):
        d = self._team()
        self._add(d['id'], 'player', REQUIRED_PLAYERS - 1)
        self._add(d['id'], 'substitute', REQUIRED_SUBSTITUTES)
        self.c.post(f"/api/events/teams/{d['id']}/complete-registration/")
        sub = TeamMember.objects.filter(team_id=d['id'], member_type='substitute').first()
        self.c.post(f"/api/events/teams/{d['id']}/remove_member/", {'member': sub.id}, format='json')
        self.assertEqual(Team.objects.get(pk=d['id']).registration_status, 'incomplete')

    def test_squad_rules_unchanged(self):
        self.assertEqual((REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES), (11, 4))
