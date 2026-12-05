"""Live Match Setup: the scorer picks one of four levels (Village / Taluk / Revenue Division / District);
it is saved on the scorecard and shown on the live board.  Fast, isolated from the big ladder suite."""
from django.test import TestCase
from rest_framework.test import APIClient

from . import cricket
from .ladder_testkit import get_or_make_village, make_admin, make_event, make_series, make_team
from .models import Match, TeamMember

API = '/api/events'
FOUR = ['Village Level', 'Taluk Level', 'Revenue Division Level', 'District Level']


def _client(user):
    c = APIClient(HTTP_HOST='localhost')
    c.force_authenticate(user)
    return c


class MatchLevelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)
        v = get_or_make_village('Viluppuram', 'Viluppuram', 'Vanur', 'Test Village')
        cls.a = make_team(cls.event, v, 'Team A', full_squad=True)
        cls.b = make_team(cls.event, v, 'Team B', full_squad=True)

    def match(self, **kw):
        return Match.objects.create(event=self.event, team_a=self.a, team_b=self.b, date='2026-11-05',
                                    time='09:00', venue='Ground', **kw)

    def lineup(self):
        bat = list(TeamMember.objects.filter(team=self.a, member_type=TeamMember.TYPE_PLAYER,
                                             status=TeamMember.STATUS_ACCEPTED).order_by('id'))
        bowl = TeamMember.objects.filter(team=self.b, member_type=TeamMember.TYPE_PLAYER,
                                         status=TeamMember.STATUS_ACCEPTED,
                                         position=TeamMember.POSITION_ALL_ROUNDER).order_by('id').first()
        return {'batting_team': self.a.id, 'striker_id': bat[0].id, 'non_striker_id': bat[1].id,
                'bowler_id': bowl.id, 'max_overs': 5}

    def init(self, match, level):
        return _client(self.admin).post(f'{API}/matches/{match.id}/cricket/init/',
                                        {**self.lineup(), 'tournament_level': level}, format='json')

    def test_the_four_levels_are_exactly_these(self):
        self.assertEqual(cricket.TOURNAMENT_LEVELS, FOUR)

    def test_each_level_is_saved_and_shown_on_the_board(self):
        for level in FOUR:
            m = self.match()
            res = self.init(m, level)
            self.assertEqual(res.status_code, 200, (level, res.data))
            self.assertEqual(res.data['cricket']['tournament_level'], level)
            board = _client(self.admin).get(f'{API}/matches/{m.id}/').data       # what the live board loads
            self.assertEqual(board['cricket']['tournament_level'], level)
            m.refresh_from_db()
            self.assertEqual(m.scorecard['tournament_level'], level)

    def test_old_levels_and_blank_are_refused_for_the_scorer(self):
        for level in ('Sub-District Level', 'College Level', 'Local Level', '', 'Zone Level'):
            res = self.init(self.match(), level)
            self.assertEqual(res.status_code, 400, level)
        self.assertIn('Village Level', res.data['detail'])

    def test_scoring_itself_is_unchanged(self):
        m = self.match()
        self.assertEqual(self.init(m, 'Taluk Level').status_code, 200)
        res = _client(self.admin).post(f'{API}/matches/{m.id}/cricket/ball/', {'event': '4'}, format='json')
        self.assertEqual(res.status_code, 200, getattr(res, 'data', None))
        card = _client(self.admin).get(f'{API}/matches/{m.id}/').data['cricket']
        self.assertEqual((card['tournament_level'], card['max_overs']), ('Taluk Level', 5))
        self.assertEqual(card['innings']['1']['runs'], 4)

    def test_ladder_match_level_is_fixed_and_reported_as_config_level(self):
        m = self.match(ladder_level='taluk')
        self.assertEqual(_client(self.admin).get(f'{API}/matches/{m.id}/').data['config_level'], 'Taluk Level')
        res = self.init(m, 'District Level')                  # a different pick is ignored, the ladder level wins
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['cricket']['tournament_level'], 'Taluk Level')

    def test_tournament_level_set_by_admin_is_kept_even_if_old(self):
        series = make_series(self.event, name='Old cup', tournament_level='Local Level')
        m = self.match(series=series)
        self.assertEqual(_client(self.admin).get(f'{API}/matches/{m.id}/').data['config_level'], 'Local Level')
        res = self.init(m, 'Village Level')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['cricket']['tournament_level'], 'Local Level')

    def test_match_without_a_fixed_level_reports_none(self):
        m = self.match()
        self.assertIsNone(_client(self.admin).get(f'{API}/matches/{m.id}/').data['config_level'])
