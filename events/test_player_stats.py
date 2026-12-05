"""Best Players lists and Team History: every figure must come from the real completed-match scorecards."""
from collections import defaultdict

from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from events import cricket, ladder, player_stats
from events.ladder_testkit import get_or_make_village, make_admin, make_event
from events.models import LadderEntry, Match, Team, TeamMember, TournamentSeries

API = '/api/events'
MARKER = 'Villupuram District Cricket Championship 2026'
LAYOUT = {'Villupuram Division': ['Taluk A', 'Taluk B'], 'Tindivanam Division': ['Taluk C', 'Taluk D']}


def client_for(user):
    client = APIClient(HTTP_HOST='localhost')
    client.force_authenticate(user)
    return client


@override_settings(ALLOWED_HOSTS=['testserver', 'localhost'])
class BestPlayersAndTeamHistoryTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for division, taluks in LAYOUT.items():
            for taluk in taluks:
                for i in range(16):
                    get_or_make_village('Villupuram', division, taluk, f'{taluk[-1]}village{i:02d}')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)
        call_command('seed_villupuram_cricket', verbosity=0)
        cls.series = list(TournamentSeries.objects.filter(description=MARKER))
        cls.village_series = next(s for s in cls.series if s.hierarchy_level == 'village')
        cls.district = next(s for s in cls.series if s.hierarchy_level == 'district')
        cls.matches = list(Match.objects.filter(series__in=cls.series, status='completed').select_related('series'))

    # -- the scorecards the lists are built from -----------------------------------------------------------------
    def test_every_completed_match_has_a_consistent_scorecard(self):
        self.assertTrue(self.matches)
        for m in self.matches:
            self.assertEqual(len(m.scorecard['innings']), 2, m.id)
            for inn in m.scorecard['innings'].values():
                st = cricket.compute_innings_stats(inn)
                bat = sum(r['runs'] for r in st['batter_stats'])
                self.assertEqual(bat + st['total_extras'], st['runs'])
                self.assertEqual(sum(r['runs'] for r in st['bowler_stats']) + st['extras']['b'] + st['extras']['lb'], st['runs'])
                self.assertLessEqual(st['legal_balls'], 60)
            totals = {inn['batting_team']: cricket.compute_innings_stats(inn)['runs'] for inn in m.scorecard['innings'].values()}
            self.assertEqual(m.team_a_score, totals[m.team_a_id])
            self.assertEqual(m.team_b_score, totals[m.team_b_id])
            self.assertEqual(player_stats.match_winner(m), m.scorecard['winner_team'])

    # -- Best Players ---------------------------------------------------------------------------------------------
    def test_best_players_api_returns_all_six_lists_from_all_four_levels(self):
        res = client_for(self.admin).get(f'{API}/tournament-series/{self.village_series.id}/best-players/')
        self.assertEqual(res.status_code, 200, res.data)
        data = res.data
        self.assertEqual(data['order'], ['player_of_tournament', 'best_batsman', 'best_bowler', 'best_all_rounder',
                                         'most_runs', 'most_wickets'])
        for key in data['order']:
            self.assertTrue(data['categories'][key]['players'], key)
        self.assertEqual(set(data['matches_by_level']), {'village', 'taluk', 'revenue_division', 'district'})
        self.assertTrue(all(n > 0 for n in data['matches_by_level'].values()))
        self.assertEqual(data['matches_counted'], len(self.matches))

    def test_most_runs_and_wickets_match_a_hand_count(self):
        runs, wickets = defaultdict(int), defaultdict(int)
        for m in self.matches:
            for inn in m.scorecard['innings'].values():
                for ball in inn['history']:
                    if ball['event'] in ('0', '1', '2', '3', '4', '6'):
                        runs[ball['batsman_id']] += int(ball['event'])
                    if ball['event'] == 'w' and ball['wicket_type'] != 'Run Out':
                        wickets[ball['bowler_id']] += 1
        data = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/').data
        top_runs = data['categories']['most_runs']['players'][0]
        self.assertEqual(top_runs['runs'], max(runs.values()))
        self.assertEqual(top_runs['runs'], runs[top_runs['player_id']])
        top_w = data['categories']['most_wickets']['players'][0]
        self.assertEqual(top_w['wickets'], max(wickets.values()))
        self.assertEqual(top_w['wickets'], wickets[top_w['player_id']])
        ranked = [p['runs'] for p in data['categories']['most_runs']['players']]
        self.assertEqual(ranked, sorted(ranked, reverse=True))
        for p in data['categories']['most_runs']['players']:              # real people, real teams
            self.assertTrue(TeamMember.objects.filter(pk=p['player_id'], team_id=p['team_id']).exists())
            self.assertTrue(p['name'] and p['team_name'] and p['village'])

    def test_level_filter_only_counts_that_level(self):
        for level in ('village', 'taluk', 'revenue_division', 'district'):
            res = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?level={level}')
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['matches_counted'], sum(1 for m in self.matches if m.series.hierarchy_level == level))
            self.assertEqual(res.data['level'], level)
        self.assertEqual(client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?level=zone').status_code, 400)

    def test_pool_filter_gives_only_that_points_tables_matches(self):
        for s in self.series:
            expected = sum(1 for m in self.matches if m.series_id == s.id)
            res = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?pool={s.id}&top=1')
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['matches_counted'], expected, s.name)
            for key in ('best_batsman', 'best_bowler', 'best_all_rounder'):
                for p in res.data['categories'][key]['players']:
                    self.assertTrue(TeamMember.objects.filter(pk=p['player_id'], team__ladder_entries__series=s).exists())
        self.assertEqual(client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?pool=999999').status_code, 404)
        self.assertEqual(client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?pool=abc').status_code, 400)

    def test_ratings_and_rules(self):
        data = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/').data
        for p in data['categories']['best_all_rounder']['players']:
            self.assertGreaterEqual(p['wickets'], 1)
            self.assertGreaterEqual(p['balls'], 6)
            self.assertGreaterEqual(p['bowl_balls'], 6)
        for p in data['categories']['best_batsman']['players']:
            self.assertGreaterEqual(p['innings'], 2)
        for p in data['categories']['best_bowler']['players']:
            self.assertGreaterEqual(p['bowl_balls'], 12)
        pot = data['categories']['player_of_tournament']['players']
        self.assertEqual(pot[0]['rank'], 1)
        self.assertEqual(pot[0]['score'], pot[0]['runs'] + 25 * pot[0]['wickets'] + 10 * pot[0]['maidens'] + 5 * pot[0]['wins'])

    def test_player_card(self):
        data = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/?top=1').data
        pid = data['categories']['most_runs']['players'][0]['player_id']
        card = client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/{pid}/').data
        self.assertEqual(card['player_id'], pid)
        self.assertEqual(sum(l['runs'] for l in card['by_level'].values()), card['runs'])
        self.assertEqual(client_for(self.admin).get(f'{API}/tournament-series/{self.district.id}/best-players/999999/').status_code, 404)

    def test_needs_login(self):
        self.assertIn(APIClient(HTTP_HOST='localhost').get(f'{API}/tournament-series/{self.district.id}/best-players/').status_code, (401, 403))

    # -- Team History -----------------------------------------------------------------------------------------------
    def champion_team(self):
        top = ladder.rank_entries(ladder._entries(self.district))[0]
        return top.team

    def test_champion_history_is_complete_and_correct(self):
        team = self.champion_team()
        res = client_for(self.admin).get(f'{API}/teams/{team.id}/history/')
        self.assertEqual(res.status_code, 200, res.data)
        h = res.data
        mine = [m for m in self.matches if team.id in (m.team_a_id, m.team_b_id)]
        scores = [m.team_a_score if m.team_a_id == team.id else m.team_b_score for m in mine]
        won = sum(1 for m in mine if player_stats.match_winner(m) == team.id)
        s = h['summary']
        self.assertEqual(s['played'], len(mine))
        self.assertEqual((s['won'], s['lost'], s['tied']), (won, len(mine) - won, 0))
        self.assertEqual(s['win_percentage'], round(won / len(mine) * 100, 1))
        self.assertEqual(s['total_runs'], sum(scores))
        self.assertEqual(s['average_score'], round(sum(scores) / len(scores), 1))
        self.assertEqual(s['highest_score']['score'], max(scores))
        self.assertEqual(s['lowest_score']['score'], min(scores))
        self.assertTrue(h['team']['is_champion'])
        self.assertIn('District Champion', [a['title'] for a in h['achievements']])
        self.assertEqual([j['level'] for j in h['journey']], ['village', 'taluk', 'revenue_division', 'district'])
        self.assertEqual(sum(j['played'] for j in h['journey']), s['played'])
        self.assertEqual(h['journey'][-1]['status'], 'champion')
        self.assertTrue(all(j['status'] == 'qualified' for j in h['journey'][:-1]))
        self.assertEqual(sum(l['played'] for l in h['by_level'].values()), s['played'])
        self.assertEqual(len(h['squad']), 11)
        self.assertEqual(sum(p['runs'] for p in h['squad']) > 0, True)
        self.assertTrue(h['recent_matches'] and h['recent_matches'][0]['opponent'])

    def test_eliminated_team_history(self):
        ranked = ladder.rank_entries(ladder._entries(self.village_series))
        team = ranked[-1].team
        h = client_for(self.admin).get(f'{API}/teams/{team.id}/history/').data
        self.assertFalse(h['team']['is_champion'])
        self.assertEqual([j['level'] for j in h['journey'] if j['reached']], ['village'])
        self.assertEqual([j['status'] for j in h['journey'][1:]], ['not_reached'] * 3)
        self.assertEqual(h['journey'][0]['status'], 'finished')
        self.assertEqual(h['journey'][0]['rank'], len(ranked))
        self.assertNotIn('District Champion', [a['title'] for a in h['achievements']])

    def test_team_without_matches_and_unknown_team(self):
        village = get_or_make_village('Villupuram', 'Villupuram Division', 'Taluk A', 'Avillage03')
        from events.ladder_testkit import make_team
        team = make_team(self.event, village, 'No Matches FC')
        h = client_for(self.admin).get(f'{API}/teams/{team.id}/history/').data
        self.assertEqual((h['summary']['played'], h['summary']['win_percentage'], h['summary']['average_score']), (0, 0.0, 0.0))
        self.assertIsNone(h['summary']['highest_score'])
        self.assertEqual(client_for(self.admin).get(f'{API}/teams/999999/history/').status_code, 404)
        self.assertFalse(any(j['reached'] for j in h['journey']))
        self.assertIsNone(h['path']['started_level'])

    def test_champion_journey_shows_how_each_level_was_reached(self):
        team = self.champion_team()
        h = client_for(self.admin).get(f'{API}/teams/{team.id}/history/').data
        j = h['journey']
        self.assertEqual([x['entry_type'] for x in j], ['direct', 'qualified', 'qualified', 'qualified'])
        self.assertEqual(j[0]['entry_display'], 'Direct Entry')
        self.assertTrue(j[0]['is_start'])
        for prev, cur in zip(j, j[1:]):
            self.assertEqual(cur['entered_from']['series'], prev['series'])
            self.assertEqual(prev['qualified_to']['series'], cur['series'])
            self.assertEqual(cur['entered_from']['rank'], prev['qualified_to']['rank'])
        self.assertEqual((h['path']['started_level'], h['path']['entered_directly'], h['path']['qualifications']),
                         ('village', True, 3))
        self.assertTrue(h['best']['best_batting'] and h['best']['best_bowling'] and h['best']['biggest_win'])

    def test_seeded_data_is_fully_connected_and_every_team_history_opens(self):
        from events.cricket_data_check import verify
        issues, stats = verify(self.event.id, MARKER)
        self.assertEqual(issues, [])
        self.assertEqual(stats['histories_built'], stats['teams'])
        client = client_for(self.admin)
        for tid in LadderEntry.objects.filter(series__in=self.series).values_list('team_id', flat=True).distinct():
            res = client.get(f'{API}/teams/{tid}/history/')
            self.assertEqual(res.status_code, 200, tid)
            reached = [j for j in res.data['journey'] if j['reached']]
            self.assertEqual(reached[0]['entry_type'], 'direct')
            self.assertTrue(all(j['entry_type'] == 'qualified' for j in reached[1:]))
        self.assertEqual(client.get(f'{API}/teams/999999/history/').data['code'], 'team_not_found')

    def test_direct_entry_team_skips_lower_levels_without_invented_records(self):
        from events.ladder_testkit import make_team
        taluk = next(s for s in self.series if s.hierarchy_level == 'taluk')
        village = get_or_make_village('Villupuram', 'Villupuram Division', 'Taluk A', 'Avillage05')
        team = make_team(self.event, village, 'Direct Entry FC')
        LadderEntry.objects.create(series=taluk, team=team, village=village, level='taluk')
        h = client_for(self.admin).get(f'{API}/teams/{team.id}/history/').data
        self.assertEqual([x['status'] for x in h['journey']][0], 'not_reached')
        taluk_stage = h['journey'][1]
        self.assertTrue(taluk_stage['reached'] and taluk_stage['is_start'])
        self.assertEqual((taluk_stage['entry_type'], taluk_stage['entry_display']), ('direct', 'Direct Entry'))
        self.assertIsNone(taluk_stage['entered_from'])
        self.assertIn('Entered directly', h['journey'][0]['note'])
        self.assertEqual((h['path']['started_level'], h['path']['entered_directly']), ('taluk', True))
        self.assertEqual(h['path']['qualifications'], 0)

    def test_history_survives_matches_outside_any_level_tournament(self):
        import datetime
        from events.ladder_testkit import make_team
        village = get_or_make_village('Villupuram', 'Villupuram Division', 'Taluk A', 'Avillage06')
        a, b = make_team(self.event, village, 'Friendly A'), make_team(self.event, village, 'Friendly B')
        Match.objects.create(event=self.event, team_a=a, team_b=b, date=datetime.date.today(), time=datetime.time(9),
                             venue='Ground', status='completed', team_a_score=50, team_b_score=40,
                             scorecard={'innings': {'1': {'history': [{'bad': 1}]}}})
        res = client_for(self.admin).get(f'{API}/teams/{a.id}/history/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual((res.data['summary']['played'], res.data['summary']['won']), (1, 1))
        self.assertEqual(len(res.data['other_matches']), 1)
        self.assertIsNone(res.data['summary']['highest_score']['level'])
        self.assertFalse(any(j['reached'] for j in res.data['journey']))
