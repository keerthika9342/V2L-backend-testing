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
        return {'toss_winner': self.a.id, 'toss_decision': 'bat', 'striker_id': bat[0].id, 'non_striker_id': bat[1].id,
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


class TossTests(TestCase):
    """The toss decides who bats first — the scorer can no longer pick the batting side directly."""

    @classmethod
    def setUpTestData(cls):
        MatchLevelTests.setUpTestData.__func__(cls)

    match = MatchLevelTests.match

    def post(self, match, **payload):
        base = {'striker_id': None, 'non_striker_id': None, 'bowler_id': None, 'max_overs': 5,
                'tournament_level': FOUR[0]}
        return _client(self.admin).post(f'{API}/matches/{match.id}/cricket/init/', {**base, **payload}, format='json')

    def squad(self, team, bowler=False):
        qs = TeamMember.objects.filter(team=team, member_type=TeamMember.TYPE_PLAYER,
                                       status=TeamMember.STATUS_ACCEPTED)
        if bowler:
            qs = qs.filter(position=TeamMember.POSITION_ALL_ROUNDER)
        return list(qs.order_by('id'))

    def start(self, match, winner, decision):
        bat_team, bowl_team = (self.a, self.b) if (winner == self.a) == (decision == 'bat') else (self.b, self.a)
        bat, bowl = self.squad(bat_team), self.squad(bowl_team, bowler=True)
        return self.post(match, toss_winner=winner.id, toss_decision=decision, striker_id=bat[0].id,
                         non_striker_id=bat[1].id, bowler_id=bowl[0].id), bat_team, bowl_team

    def test_toss_is_required(self):
        m = self.match()
        bat, bowl = self.squad(self.a), self.squad(self.b, bowler=True)
        res = self.post(m, striker_id=bat[0].id, non_striker_id=bat[1].id, bowler_id=bowl[0].id)
        self.assertEqual(res.status_code, 400)
        self.assertIn('toss', res.data['detail'].lower())
        res = self.post(m, toss_winner=self.a.id, striker_id=bat[0].id, non_striker_id=bat[1].id, bowler_id=bowl[0].id)
        self.assertEqual(res.status_code, 400)                      # winner but no bat/bowl choice
        m.refresh_from_db()
        self.assertEqual(m.scorecard, {})

    def test_toss_winner_must_be_in_the_match_and_choice_valid(self):
        m = self.match()
        bat, bowl = self.squad(self.a), self.squad(self.b, bowler=True)
        lineup = dict(striker_id=bat[0].id, non_striker_id=bat[1].id, bowler_id=bowl[0].id)
        self.assertEqual(self.post(m, toss_winner=999999, toss_decision='bat', **lineup).status_code, 400)
        self.assertEqual(self.post(m, toss_winner=self.a.id, toss_decision='field', **lineup).status_code, 400)

    def test_all_four_toss_outcomes_pick_the_right_batting_side(self):
        for winner_is_a, decision in [(True, 'bat'), (True, 'bowl'), (False, 'bat'), (False, 'bowl')]:
            m = self.match()
            winner = self.a if winner_is_a else self.b
            res, bat_team, bowl_team = self.start(m, winner, decision)
            self.assertEqual(res.status_code, 200, (winner_is_a, decision, res.data))
            inn = res.data['cricket']['innings']['1']
            self.assertEqual(inn['batting_team'], bat_team.id)
            self.assertEqual(inn['bowling_team'], bowl_team.id)
            toss = res.data['cricket']['toss']
            self.assertEqual(toss, {'winner_team': winner.id, 'decision': decision, 'batting_first_team': bat_team.id})
            verb = 'bat' if decision == 'bat' else 'bowl'
            self.assertEqual(res.data['cricket']['toss_text'], f'{winner.name} won the toss and elected to {verb}')

    def test_opening_lineup_must_match_the_side_the_toss_put_in_to_bat(self):
        m = self.match()
        # Team A wins and BOWLS, so Team B bats — Team A's players are the wrong lineup.
        wrong_bat, wrong_bowl = self.squad(self.a), self.squad(self.b, bowler=True)
        res = self.post(m, toss_winner=self.a.id, toss_decision='bowl', striker_id=wrong_bat[0].id,
                        non_striker_id=wrong_bat[1].id, bowler_id=wrong_bowl[0].id)
        self.assertEqual(res.status_code, 400)

    def test_toss_survives_to_the_second_innings_and_the_board(self):
        m = self.match()
        res, bat_team, _ = self.start(m, self.b, 'bowl')
        self.assertEqual(res.status_code, 200)
        board = _client(self.admin).get(f'{API}/matches/{m.id}/').data
        self.assertEqual(board['cricket']['toss']['winner_team'], self.b.id)
        self.assertEqual(board['cricket']['innings']['1']['batting_team'], self.a.id)

    def test_cannot_re_toss_once_scoring_has_started(self):
        m = self.match()
        self.assertEqual(self.start(m, self.a, 'bat')[0].status_code, 200)
        self.assertEqual(self.start(m, self.b, 'bat')[0].status_code, 400)
