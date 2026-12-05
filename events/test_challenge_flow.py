"""Challenge Team flow for a registered team inside a Cricket level tournament.

    python manage.py test events.test_challenge_flow
"""
from rest_framework.test import APIClient

from .ladder_testkit import get_or_make_village, make_admin, make_event, make_team, assign_zone
from .models import ChallengeRequest, Match, Team

API = '/api/events'


def client_for(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


from django.test import TestCase


class ChallengeFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.v1 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part I')
        cls.v2 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part II')
        cls.other = get_or_make_village('Chennai', 'Chennai North', 'Perambur', 'Sembium')
        assign_zone('North Zone', 'Chennai')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)
        res = client_for(cls.admin).post(f'{API}/tournament-series/', {
            'event': cls.event.id, 'name': 'Village cup', 'hierarchy_level': 'village',
            'taluk': cls.v1.taluk_id, 'qualification_count': 2}, format='json')
        assert res.status_code == 201, res.data
        cls.sid = res.data['id']

    def join(self, team):
        r = client_for(team.team_leader).post(f'{API}/tournament-series/{self.sid}/join/', {'team': team.id}, format='json')
        self.assertEqual(r.status_code, 201, r.data)

    def approve_all(self):
        for r in client_for(self.admin).get(f'{API}/tournament-series/{self.sid}/registrations/?status=pending').data:
            res = client_for(self.admin).post(f'{API}/tournament-series/{self.sid}/registrations/{r["id"]}/review/',
                                              {'action': 'approve'}, format='json')
            self.assertEqual(res.status_code, 200, res.data)

    def entry(self, team):
        return client_for(team.team_leader).get(f'{API}/tournament-series/{self.sid}/ladder/entry/?team={team.id}').data

    def send(self, a, b, **extra):
        return client_for(a.team_leader).post(f'{API}/challenge-requests/', {
            'challenger_team': a.id, 'opponent_team': b.id, 'event': self.event.id, 'series': self.sid, **extra}, format='json')

    def setUp(self):
        self.a = make_team(self.event, self.v1, 'Alpha')
        self.b = make_team(self.event, self.v2, 'Bravo')
        self.c = make_team(self.event, self.v1, 'Charlie')
        self.d = make_team(self.event, self.v2, 'Delta')
        self.unapproved = make_team(self.event, self.v1, 'Pending FC')
        self.elsewhere = make_team(self.event, self.other, 'Elsewhere')
        for t in (self.a, self.b, self.c, self.d, self.unapproved):
            self.join(t)
        # approve everyone except the one we want left pending
        for r in client_for(self.admin).get(f'{API}/tournament-series/{self.sid}/registrations/?status=pending').data:
            if r['team'] != self.unapproved.id:
                client_for(self.admin).post(f'{API}/tournament-series/{self.sid}/registrations/{r["id"]}/review/',
                                            {'action': 'approve'}, format='json')

    def test_opponent_list_only_approved_same_tournament_teams(self):
        data = self.entry(self.a)
        self.assertTrue(data['joined'])
        names = {o['team_name'] for o in data['opponents']}
        self.assertEqual(names, {'Bravo', 'Charlie', 'Delta'})        # not itself, not pending, not another taluk
        self.assertTrue(all(o['can_challenge'] for o in data['opponents']), data['opponents'])

    def test_send_accept_and_busy_teams_are_blocked(self):
        r = self.send(self.a, self.b, message='Let us play')
        self.assertEqual(r.status_code, 201, r.data)
        cid = r.data['id']
        # challenger now has a challenge waiting; opponents are not selectable until it is answered
        mine = {o['team_name']: o for o in self.entry(self.a)['opponents']}
        self.assertFalse(mine['Charlie']['can_challenge'])
        # opponent sees it as incoming, status pending
        listing = client_for(self.b.team_leader).get(f'{API}/tournament-series/{self.sid}/ladder/challenges/').data
        self.assertEqual([(c['challenger_team_name'], c['status']) for c in listing], [('Alpha', 'pending')])
        # self challenge and double challenge are refused
        self.assertEqual(self.send(self.a, self.a).status_code, 400)
        self.assertEqual(self.send(self.a, self.c).status_code, 400)
        acc = client_for(self.b.team_leader).post(f'{API}/challenge-requests/{cid}/accept/')
        self.assertEqual(acc.status_code, 200, acc.data)
        self.assertTrue(Match.objects.filter(challenge_id=cid).exists())
        # a team that already has a match cannot be challenged by someone else
        res = self.send(self.c, self.a)
        self.assertEqual(res.status_code, 400)
        rows = {o['team_name']: o for o in self.entry(self.c)['opponents']}
        self.assertFalse(rows['Alpha']['can_challenge'])
        self.assertFalse(rows['Bravo']['can_challenge'])
        self.assertTrue(rows['Delta']['can_challenge'])
        done = client_for(self.a.team_leader).get(f'{API}/tournament-series/{self.sid}/ladder/challenges/').data
        self.assertEqual([c['status'] for c in done], ['approved'])

    def test_decline_frees_both_teams(self):
        cid = self.send(self.a, self.b).data['id']
        res = client_for(self.b.team_leader).post(f'{API}/challenge-requests/{cid}/decline/', {'reason': 'no'}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        ch = ChallengeRequest.objects.get(pk=cid)
        self.assertEqual(ch.status, ChallengeRequest.STATUS_REJECTED)
        self.assertTrue(self.entry(self.a)['opponents'][0]['can_challenge'] or
                        any(o['can_challenge'] for o in self.entry(self.a)['opponents']))

    def test_unapproved_or_other_pool_team_cannot_be_challenged(self):
        self.assertEqual(self.send(self.a, self.unapproved).status_code, 400)
        self.assertEqual(self.send(self.a, self.elsewhere).status_code, 400)

    def test_team_serializer_flags_for_the_detail_page(self):
        t = client_for(self.a.team_leader).get(f'{API}/teams/{self.a.id}/').data
        self.assertTrue(t['can_challenge'])
        self.assertEqual(t['challenge_status'], 'available')
        self.send(self.a, self.b)
        t = client_for(self.a.team_leader).get(f'{API}/teams/{self.a.id}/').data
        self.assertNotEqual(t['challenge_status'], 'available')

    def test_team_tournaments_endpoint_says_where_the_team_stands(self):
        got = client_for(self.a.team_leader).get(f'{API}/teams/{self.a.id}/ladder-tournaments/').data['tournaments']
        self.assertEqual([(t['series'], t['state'], t['level']) for t in got], [(self.sid, 'joined', 'village')])
        self.assertEqual(got[0]['place_name'], 'Tondiarpet')
        waiting = client_for(self.unapproved.team_leader).get(f'{API}/teams/{self.unapproved.id}/ladder-tournaments/').data['tournaments']
        self.assertEqual([(t['series'], t['state']) for t in waiting], [(self.sid, 'pending')])
        none = client_for(self.elsewhere.team_leader).get(f'{API}/teams/{self.elsewhere.id}/ladder-tournaments/').data['tournaments']
        self.assertEqual(none, [])
        # somebody else's team is not visible
        self.assertEqual(client_for(self.b.team_leader).get(f'{API}/teams/{self.a.id}/ladder-tournaments/').status_code, 403)

    def test_withdrawn_and_expired_challenges_report_why_they_closed(self):
        cid = self.send(self.a, self.b).data['id']
        res = client_for(self.a.team_leader).post(f'{API}/challenge-requests/{cid}/withdraw/')
        self.assertEqual(res.status_code, 200, res.data)
        row = client_for(self.b.team_leader).get(f'{API}/challenge-requests/').data[0]
        self.assertEqual((row['status'], row['closed_reason'], row['ladder_series']), ('rejected', 'withdrawn', self.sid))
        # after it closed both teams can challenge again
        self.assertEqual(self.send(self.a, self.b).status_code, 201)
