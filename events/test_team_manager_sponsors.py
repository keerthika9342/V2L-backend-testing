"""Create Team: optional Team Manager (defaults to the Team Leader) and optional Sponsors (0..n)."""
import json
from rest_framework.test import APIClient
from django.test import TestCase

from accounts.models import User
from .models import Event, Team, TeamSponsor, REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES


class TeamManagerSponsorTests(TestCase):
    def setUp(self):
        self.event = Event.objects.create(
            name='Village Cricket', event_type='Cricket', event_date='2026-12-20', event_time='10:00:00',
            venue='Ground', description='d', registration_start_date='2026-01-01',
            registration_end_date='2026-12-30', max_teams=50, status=Event.STATUS_OPEN,
            created_by=User.objects.create_user(email='o@x.com', password='p', full_name='Org', mobile='9000000000', role='leader'),
        )
        self.n = 0

    def _client(self):
        self.n += 1
        u = User.objects.create_user(email=f'l{self.n}@x.com', password='p', full_name=f'Leader {self.n}',
                                     mobile=f'98765432{self.n:02d}', role='leader')
        c = APIClient(); c.force_authenticate(u)
        return c, u

    def _post(self, c, **extra):
        data = {'event': self.event.id, 'name': f'Team {self.n}', 'contact_number': '9876543210', 'email': 'a@b.com'}
        data.update(extra)
        return c.post('/api/events/teams/', data, format='multipart')

    def test_no_manager_no_sponsor_defaults_to_leader(self):
        c, u = self._client()
        r = self._post(c)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data['manager']['is_team_leader'])
        self.assertEqual(r.data['manager']['name'], u.full_name)
        self.assertFalse(r.data['has_separate_manager'])
        self.assertEqual(r.data['sponsors'], [])

    def test_blank_sponsor_rows_and_empty_string_are_not_errors(self):
        c, _ = self._client()
        self.assertEqual(self._post(c, sponsors='').status_code, 201)
        c, _ = self._client()
        r = self._post(c, sponsors=json.dumps([{'name': '', 'email': ''}, {}]))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['sponsors'], [])

    def test_separate_manager_replaces_leader(self):
        c, _ = self._client()
        r = self._post(c, manager_name='Ravi Kumar', manager_mobile='+91 98765 11111', manager_email='r@x.com')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertFalse(r.data['manager']['is_team_leader'])
        self.assertEqual(r.data['manager']['name'], 'Ravi Kumar')
        self.assertEqual(r.data['manager']['mobile'], '9876511111')

    def test_manager_details_without_name_fall_back_to_leader(self):
        c, u = self._client()
        r = self._post(c, manager_mobile='9876511111')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data['manager']['is_team_leader'])

    def test_invalid_manager_mobile_rejected(self):
        c, _ = self._client()
        self.assertEqual(self._post(c, manager_name='Ravi', manager_mobile='123').status_code, 400)

    def test_one_and_many_sponsors(self):
        c, _ = self._client()
        r = self._post(c, sponsors=json.dumps([{'name': 'Sri Stores'}]))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual([s['name'] for s in r.data['sponsors']], ['Sri Stores'])
        c, _ = self._client()
        r = self._post(c, sponsors=json.dumps([
            {'name': 'A Traders', 'contact_number': '9876500000'}, {'name': 'B Mills', 'email': 'b@x.com'}, {'name': ''}]))
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(len(r.data['sponsors']), 2)
        self.assertEqual(TeamSponsor.objects.filter(team_id=r.data['id']).count(), 2)

    def test_sponsor_with_details_but_no_name_is_rejected(self):
        c, _ = self._client()
        self.assertEqual(self._post(c, sponsors=json.dumps([{'email': 'b@x.com'}])).status_code, 400)

    def test_update_sponsors_and_manager(self):
        c, _ = self._client()
        tid = self._post(c, sponsors=json.dumps([{'name': 'Old'}])).data['id']
        r = c.patch(f'/api/events/teams/{tid}/', {'manager_name': 'Mani', 'sponsors': json.dumps([{'name': 'New1'}, {'name': 'New2'}])}, format='multipart')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['manager']['name'], 'Mani')
        self.assertEqual([s['name'] for s in r.data['sponsors']], ['New1', 'New2'])
        # PATCH without sponsors leaves them alone; clearing the manager name restores the leader
        r = c.patch(f'/api/events/teams/{tid}/', {'manager_name': ''}, format='multipart')
        self.assertTrue(r.data['manager']['is_team_leader'])
        self.assertEqual(len(r.data['sponsors']), 2)
        r = c.patch(f'/api/events/teams/{tid}/', {'sponsors': '[]'}, format='multipart')
        self.assertEqual(r.data['sponsors'], [])

    def test_squad_structure_unchanged(self):
        c, _ = self._client()
        r = self._post(c)
        self.assertEqual((r.data['required_players'], r.data['required_substitutes']), (REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES))
        self.assertEqual((REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES), (11, 4))
        self.assertEqual(r.data['max_members'] >= 15, True)
