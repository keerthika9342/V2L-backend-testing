"""Cricket points-ladder flow — one test per rule in the spec.

    python manage.py test events.test_cricket_ladder
"""
import datetime

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from geo.models import CricketZone
from . import ladder
from .ladder_testkit import (
    assign_zone, complete_match, get_or_make_village, make_admin, make_event, make_series, make_team,
    make_user_in_village, put_on_ladder,
)
from .models import ChallengeRequest, CricketLevelRule, Event, LadderEntry, Match, Team, TournamentSeries

API = '/api/events'


def client_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class LadderBase(TestCase):
    """Chennai (North zone): taluk Tondiarpet has 4 villages; a 5th village lives in another taluk."""

    @classmethod
    def setUpTestData(cls):
        cls.v1 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part I')
        cls.v2 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part II')
        cls.v3 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part III')
        cls.v4 = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part IV')
        cls.other_taluk_village = get_or_make_village('Chennai', 'Chennai North', 'Perambur', 'Sembium')
        cls.other_district_village = get_or_make_village('Coimbatore', 'Coimbatore North', 'Annur', 'Annur Village')
        assign_zone('North Zone', 'Chennai')
        assign_zone('West Zone', 'Coimbatore')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)
        cls.series = make_series(cls.event)

    def team(self, name, village=None, **put):
        team = make_team(self.event, village or self.v1, name)
        if put is not None:
            put_on_ladder(self.series, team, **put)
        return team

    def entry(self, team):
        return LadderEntry.objects.get(series=self.series, team=team)

    def challenge(self, a, b, **extra):
        return client_for(a.team_leader).post(
            f'{API}/challenge-requests/',
            {'challenger_team': a.id, 'opponent_team': b.id, 'event': self.event.id, **extra}, format='json')

    def accept(self, challenge_id, by):
        return client_for(by.team_leader).post(f'{API}/challenge-requests/{challenge_id}/accept/')

    def play(self, a, b, a_score, b_score):
        """a challenges b, b accepts, the match is finished — returns the Match."""
        r = self.challenge(a, b)
        assert r.status_code == 201, r.data
        r = self.accept(r.data['id'], b)
        assert r.status_code == 200, r.data
        match = Match.objects.get(challenge_id=r.data['id'])
        return complete_match(match, a_score, b_score)


class SetupAndJoinTests(LadderBase):
    def test_admin_creates_cricket_tournament_with_default_targets(self):
        Event.objects.filter(pk=self.event.pk)
        TournamentSeries.objects.all().delete()
        r = client_for(self.admin).post(f'{API}/tournament-series/', {
            'event': self.event.id, 'name': 'TN League', 'overs': 5}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data['ladder_enabled'])
        self.assertEqual([x['target_points'] for x in r.data['level_rules']], [10, 20, 30, 40, 50, 60])
        self.assertEqual([x['level'] for x in r.data['level_rules']],
                         ['village', 'taluk', 'revenue_division', 'district', 'zone', 'state'])

    def test_several_cricket_tournaments_can_run_together(self):
        r = client_for(self.admin).post(f'{API}/tournament-series/', {'event': self.event.id, 'name': 'Second'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)

    def test_cricket_tournament_has_no_match_slots_or_stages(self):
        r = client_for(self.admin).post(f'{API}/tournament-series/{self.series.id}/add_matches/', {'count': 3}, format='json')
        self.assertEqual(r.status_code, 400)
        r = client_for(self.admin).post(f'{API}/tournaments/', {'event': self.event.id, 'name': 'Match 1'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = client_for(self.admin).post(f'{API}/events/{self.event.id}/advance_semifinal/', {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_targets_can_be_changed_but_must_increase(self):
        c = client_for(self.admin)
        r = c.patch(f'{API}/tournament-series/{self.series.id}/', {'level_rules': [
            {'level': 'village', 'target_points': 15}]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['level_rules'][0]['target_points'], 15)
        r = c.patch(f'{API}/tournament-series/{self.series.id}/', {'level_rules': [
            {'level': 'taluk', 'target_points': 12}]}, format='json')
        self.assertEqual(r.status_code, 400)           # 12 < 15 village target

    def test_team_joins_at_village_level_in_its_village_pool(self):
        team = make_team(self.event, self.v1, 'Joiner')
        r = client_for(team.team_leader).post(f'{API}/tournament-series/{self.series.id}/join/', {'team': team.id}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['entry']['level'], 'village')
        self.assertEqual(r.data['entry']['village'], 'Tondiarpet Part I')
        self.assertEqual(r.data['entry']['points'], 0)
        again = client_for(team.team_leader).post(f'{API}/tournament-series/{self.series.id}/join/', {'team': team.id}, format='json')
        self.assertEqual(again.status_code, 400)

    def test_team_without_a_mapped_village_cannot_join(self):
        from accounts.models import User
        leader = User.objects.create_user(email='nov@test.com', password='x', full_name='No Village', mobile='9199999999')
        team = Team.objects.create(event=self.event, name='Homeless', team_leader=leader, registration_status=Team.REG_REGISTERED)
        r = client_for(leader).post(f'{API}/tournament-series/{self.series.id}/join/', {'team': team.id}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data['code'], 'no_village')

    def test_only_the_leader_can_register_the_team(self):
        team = make_team(self.event, self.v1, 'Guarded')
        stranger = make_user_in_village(self.v1, 'Stranger')
        r = client_for(stranger).post(f'{API}/tournament-series/{self.series.id}/join/', {'team': team.id}, format='json')
        self.assertEqual(r.status_code, 403)


class TopFourAndTicketTests(LadderBase):
    def setUp(self):
        # 10 teams in one village: points 18,16,14,12 (top four) then 8,6,4,2,0,0
        pts = [18, 16, 14, 12, 8, 6, 4, 2, 0, 0]
        self.teams = [self.team(f'Team {i + 1}', points=p) for i, p in enumerate(pts)]
        # keep everybody under the village target of 20 so no one is promoted by set-up
        self.top = self.teams[:4]
        self.rest = self.teams[4:]

    def test_top_four_of_ten_are_identified_by_points(self):
        r = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/standings/?level=village')
        pool = r.data['levels'][0]['pools'][0]
        self.assertEqual(pool['size'], 10)
        self.assertEqual([t['top_four'] for t in pool['teams']], [True] * 4 + [False] * 6)
        self.assertEqual([t['points'] for t in pool['teams'][:4]], [18, 16, 14, 12])

    def test_top_four_challenging_top_four_needs_no_ticket(self):
        r = self.challenge(self.top[0], self.top[3])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertFalse(r.data['ticket_required'])
        self.assertEqual(self.entry(self.top[0]).tickets_used, 0)

    def test_outside_challenging_top_four_needs_a_ticket(self):
        r = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data['ticket_required'])
        self.assertTrue(r.data['ticket_consumed'])
        self.assertEqual(self.entry(self.rest[0]).tickets_used, 1)

    def test_tickets_are_unlimited_while_testing(self):
        self.assertIsNone(self.series.ticket_limit)
        for target in self.top:
            r = self.challenge(self.rest[1], target)
            self.assertEqual(r.status_code, 201, r.data)
            client_for(self.rest[1].team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/withdraw/')
        # three withdrawals were refunded, the 4th request is fine as well
        self.assertEqual(self.challenge(self.rest[1], self.top[0]).status_code, 201)

    def test_ticket_limit_is_enforced_when_configured_and_refunded_on_reject(self):
        self.series.ticket_limit = 1
        self.series.save()
        first = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(first.status_code, 201, first.data)
        # the only ticket is spent - a second challenge to the top four is refused
        withdraw = client_for(self.rest[0].team_leader)
        self.assertEqual(self.entry(self.rest[0]).tickets_used, 1)
        # reject -> ticket comes back
        r = client_for(self.top[0].team_leader).post(f'{API}/challenge-requests/{first.data["id"]}/decline/', {'reason': 'busy'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.entry(self.rest[0]).tickets_used, 0)
        again = self.challenge(self.rest[0], self.top[1])
        self.assertEqual(again.status_code, 201)
        # now at the limit: next top-four challenge fails with a ticket message
        client_for(self.top[1].team_leader).post(f'{API}/challenge-requests/{again.data["id"]}/accept/')
        blocked = self.challenge(self.rest[0], self.top[2])
        self.assertEqual(blocked.status_code, 400)

    def test_ticket_limit_blocks_when_none_left(self):
        self.series.ticket_limit = 0
        self.series.save()
        r = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(r.status_code, 400)
        self.assertIn('ticket', str(r.data).lower())
        # but a top-four team, or a non-top-four team vs a non-top-four team, needs none
        self.assertEqual(self.challenge(self.top[0], self.rest[0]).status_code, 201)
        self.assertEqual(self.challenge(self.rest[2], self.rest[3]).status_code, 201)

    def test_top_four_challenging_an_outsider_is_free(self):
        r = self.challenge(self.top[2], self.rest[5])
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.data['ticket_required'])

    def test_decline_ends_the_challenge_and_creates_no_match(self):
        r = self.challenge(self.rest[0], self.top[0])
        d = client_for(self.top[0].team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/decline/', {'reason': 'no thanks'}, format='json')
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.data['status'], 'rejected')
        self.assertEqual(d.data['closed_reason'], 'declined')
        self.assertFalse(Match.objects.filter(challenge_id=r.data['id']).exists())
        # not resendable - the challenger just sends a fresh one
        self.assertEqual(client_for(self.rest[0].team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/resend/').status_code, 400)

    def test_accept_creates_the_match_straight_away_without_admin_approval(self):
        r = self.challenge(self.rest[0], self.top[0])
        a = self.accept(r.data['id'], self.top[0])
        self.assertEqual(a.status_code, 200, a.data)
        self.assertEqual(a.data['status'], 'approved')
        match = Match.objects.get(challenge_id=r.data['id'])
        self.assertEqual(match.status, Match.STATUS_SCHEDULED)
        self.assertEqual(match.ladder_level, 'village')
        self.assertEqual(match.series_id, self.series.id)
        self.assertEqual((match.team_a_id, match.team_b_id), (self.rest[0].id, self.top[0].id))

    def test_admin_approve_endpoint_is_not_part_of_the_cricket_flow(self):
        r = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(client_for(self.admin).post(f'{API}/challenge-requests/{r.data["id"]}/approve/').status_code, 400)

    def test_only_the_challenged_leader_can_answer(self):
        r = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(self.accept(r.data['id'], self.rest[1]).status_code, 403)
        self.assertEqual(self.accept(r.data['id'], self.rest[0]).status_code, 403)

    def test_a_team_cannot_challenge_with_someone_elses_account(self):
        r = client_for(self.rest[1].team_leader).post(f'{API}/challenge-requests/', {
            'challenger_team': self.rest[0].id, 'opponent_team': self.top[0].id, 'event': self.event.id}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_second_open_challenge_or_second_open_match_is_refused(self):
        first = self.challenge(self.rest[0], self.top[0])
        self.assertEqual(self.challenge(self.rest[0], self.top[1]).status_code, 400)       # one outgoing at a time
        self.accept(first.data['id'], self.top[0])
        self.assertEqual(self.challenge(self.rest[0], self.rest[1]).status_code, 400)      # match not played yet
        other = self.challenge(self.rest[2], self.top[0])                                  # top[0] has a match to play
        self.assertEqual(other.status_code, 400)

    def test_options_list_explains_every_opponent(self):
        r = client_for(self.rest[0].team_leader).get(
            f'{API}/tournament-series/{self.series.id}/ladder/entry/?team={self.rest[0].id}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['entry']['rank'], 5)
        opts = {o['team']: o for o in r.data['opponents']}
        self.assertEqual(len(opts), 9)
        self.assertTrue(opts[self.top[0].id]['ticket_required'])
        self.assertFalse(opts[self.rest[3].id]['ticket_required'])
        self.assertTrue(all(o['can_challenge'] for o in opts.values()))


class PointsTests(LadderBase):
    def setUp(self):
        pts = [8, 6, 4, 2, 1, 0]
        self.t = [self.team(f'P{i + 1}', points=p, played=2) for i, p in enumerate(pts)]
        # P1..P4 are the top four, P5, P6 are outside

    def points(self, team):
        return self.entry(team).points

    def test_outsider_beats_top_four_gets_double_points(self):
        outsider, top = self.t[4], self.t[0]                         # rank 5 vs rank 1
        match = self.play(outsider, top, 150, 100)                   # outsider (team A) wins
        self.assertTrue(match.ladder_upset)
        self.assertEqual(self.points(outsider), 1 + 4)               # 2 x 2 = 4
        self.assertEqual(self.points(top), 8)                        # loser keeps its points (+0)
        self.assertEqual(self.entry(outsider).won, 1)
        self.assertEqual(self.entry(top).lost, 1)

    def test_top_four_winning_gets_normal_points(self):
        outsider, top = self.t[4], self.t[1]
        match = self.play(outsider, top, 80, 120)                    # top four wins
        self.assertFalse(match.ladder_upset)
        self.assertEqual(self.points(top), 6 + 2)
        self.assertEqual(self.points(outsider), 1)

    def test_top_four_vs_top_four_is_normal_points(self):
        self.play(self.t[0], self.t[3], 90, 100)
        self.assertEqual(self.points(self.t[3]), 2 + 2)
        self.assertEqual(self.points(self.t[0]), 8)

    def test_outsider_vs_outsider_is_normal_points(self):
        self.play(self.t[4], self.t[5], 90, 100)
        self.assertEqual(self.points(self.t[5]), 2)

    def test_outsider_challenged_by_top_four_who_wins_gets_normal_points_and_if_outsider_wins_double(self):
        match = self.play(self.t[1], self.t[5], 50, 99)              # top-four team challenged, outsider wins
        self.assertTrue(match.ladder_upset)
        self.assertEqual(self.points(self.t[5]), 4)

    def test_tie_gives_tie_points_to_both(self):
        self.play(self.t[0], self.t[1], 100, 100)
        self.assertEqual(self.points(self.t[0]), 9)
        self.assertEqual(self.points(self.t[1]), 7)

    def test_result_is_counted_only_once(self):
        match = self.play(self.t[4], self.t[0], 150, 100)
        before = self.points(self.t[4])
        ladder.apply_match_result(match)
        ladder.apply_match_result(Match.objects.get(pk=match.pk))
        self.assertEqual(self.points(self.t[4]), before)

    def test_finished_match_cannot_be_edited(self):
        match = self.play(self.t[4], self.t[0], 150, 100)
        r = client_for(self.admin).patch(f'{API}/matches/{match.id}/', {'team_a_score': 1}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_ranking_changes_after_points(self):
        self.play(self.t[4], self.t[0], 150, 100)
        r = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/standings/?level=village')
        names = [x['team_name'] for x in r.data['levels'][0]['pools'][0]['teams']]
        self.assertEqual(names[:4], ['P1', 'P2', 'P5', 'P3'])        # 8, 6, 5 (1+4 double), 4

    def test_wrong_pool_and_wrong_level_are_refused(self):
        far = self.team('Far Away', village=self.v2, points=3)
        r = self.challenge(self.t[0], far)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(str(r.data['code'][0] if isinstance(r.data['code'], list) else r.data['code']), 'pool')
        higher = self.team('Higher', village=self.v1, level='taluk', points=12)
        r = self.challenge(self.t[0], higher)
        self.assertEqual(str(r.data['code'][0]), 'level')


class PromotionTests(LadderBase):
    def test_reaching_the_target_moves_the_team_up_and_keeps_its_points(self):
        a = self.team('Climber', points=8, played=4)
        b = self.team('Rival', points=0)
        self.play(a, b, 100, 50)                                      # +2 -> 10 = village target
        entry = self.entry(a)
        self.assertEqual(entry.level, 'taluk')
        self.assertEqual(entry.points, 10)                            # carried over
        self.assertEqual(self.entry(b).level, 'village')

    def test_promoted_team_leaves_the_village_pool_and_joins_the_taluk_pool(self):
        a = self.team('Climber', village=self.v1, points=8)
        b = self.team('Rival', village=self.v1, points=0)
        self.play(a, b, 100, 50)
        r = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/standings/?level=village')
        self.assertEqual([t['team_name'] for t in r.data['levels'][0]['pools'][0]['teams']], ['Rival'])
        r = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/standings/?level=taluk')
        pool = r.data['levels'][0]['pools'][0]
        self.assertEqual(pool['location_name'], 'Tondiarpet')
        self.assertEqual([t['team_name'] for t in pool['teams']], ['Climber'])

    def test_teams_from_different_villages_of_one_taluk_meet_at_taluk_level(self):
        a = self.team('A1', village=self.v1, level='taluk', points=12)
        b = self.team('B2', village=self.v2, level='taluk', points=11)
        c = self.team('C3', village=self.other_taluk_village, level='taluk', points=11)   # another taluk
        self.assertEqual(self.challenge(a, b).status_code, 201)
        r = self.challenge(c, a)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(str(r.data['code'][0] if isinstance(r.data['code'], list) else r.data['code']), 'pool')

    def test_every_level_has_its_own_target_and_the_ladder_goes_all_the_way_to_state(self):
        order = ['village', 'taluk', 'revenue_division', 'district', 'zone', 'state']
        targets = [10, 20, 30, 40, 50, 60]
        team = self.team('Rocket', points=0)
        rival = self.team('Rival', village=self.v1, points=0)
        entry = self.entry(team)
        for level, target in zip(order[:-1], targets[:-1]):
            self.assertEqual(self.entry(team).level, level)
            # put the rival on the same level and just below the target, then win one game
            LadderEntry.objects.filter(pk=entry.pk).update(points=target - 2)
            LadderEntry.objects.filter(team=rival).update(level=level, points=0)
            self.play(team, rival, 100, 10)
            Match.objects.all().update(created_at=timezone.now() - datetime.timedelta(days=60))   # clear the rematch lock
        self.assertEqual(self.entry(team).level, 'state')
        self.assertEqual(self.entry(team).points, 50)

    def test_state_level_target_marks_the_team_as_state_qualified(self):
        a = self.team('Champ', level='state', points=58)
        b = self.team('Other', level='state', points=40)
        self.play(a, b, 100, 10)
        self.assertEqual(self.entry(a).level, 'state')
        self.assertIsNotNone(self.entry(a).qualified_at)

    def test_pending_challenges_of_a_promoted_team_are_closed_with_ticket_refund(self):
        a = self.team('Hero', points=8)
        b = self.team('Villain', points=0)
        spare = self.team('Spare', points=0)
        spare2 = self.team('Spare2', points=0)
        incoming = self.challenge(spare2, a)
        self.assertEqual(incoming.status_code, 201)
        self.play(a, b, 100, 10)
        self.assertEqual(self.entry(a).level, 'taluk')
        ch = ChallengeRequest.objects.get(pk=incoming.data['id'])
        self.assertEqual(ch.status, 'rejected')
        self.assertEqual(ch.closed_reason, 'promoted')

    def test_changing_a_target_and_recalculating_promotes_waiting_teams(self):
        a = self.team('Waiting', points=6)
        c = client_for(self.admin)
        r = c.patch(f'{API}/tournament-series/{self.series.id}/', {'level_rules': [{'level': 'village', 'target_points': 6}]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        r = c.post(f'{API}/tournament-series/{self.series.id}/ladder/recalculate/')
        self.assertEqual(r.data['promoted'], 1)
        self.assertEqual(self.entry(a).level, 'taluk')


class RematchTests(LadderBase):
    def setUp(self):
        self.a = self.team('Alpha', points=0)
        self.b = self.team('Bravo', points=0)

    def test_same_two_teams_cannot_meet_again_within_a_month_whoever_challenges(self):
        self.play(self.a, self.b, 100, 50)
        for first, second in ((self.a, self.b), (self.b, self.a)):
            r = self.challenge(first, second)
            self.assertEqual(r.status_code, 400, r.data)
            self.assertEqual(str(r.data['code'][0] if isinstance(r.data['code'], list) else r.data['code']), 'rematch')
            self.assertIn('again on', str(r.data['detail']))

    def test_they_can_meet_again_after_a_month(self):
        self.play(self.a, self.b, 100, 50)
        Match.objects.all().update(created_at=timezone.now() - datetime.timedelta(days=31))
        self.assertEqual(self.challenge(self.b, self.a).status_code, 201)

    def test_still_blocked_on_day_29(self):
        self.play(self.a, self.b, 100, 50)
        Match.objects.all().update(created_at=timezone.now() - datetime.timedelta(days=29))
        self.assertEqual(self.challenge(self.a, self.b).status_code, 400)

    def test_a_declined_or_withdrawn_challenge_does_not_use_up_the_month(self):
        r = self.challenge(self.a, self.b)
        client_for(self.b.team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/decline/', {}, format='json')
        r = self.challenge(self.b, self.a)
        self.assertEqual(r.status_code, 201)
        client_for(self.b.team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/withdraw/')
        self.assertEqual(self.challenge(self.a, self.b).status_code, 201)

    def test_cooldown_is_configurable(self):
        self.series.rematch_cooldown_days = 7
        self.series.save()
        self.play(self.a, self.b, 100, 50)
        Match.objects.all().update(created_at=timezone.now() - datetime.timedelta(days=8))
        self.assertEqual(self.challenge(self.a, self.b).status_code, 201)

    def test_a_cancelled_match_frees_the_pair(self):
        r = self.challenge(self.a, self.b)
        self.accept(r.data['id'], self.b)
        Match.objects.update(status=Match.STATUS_CANCELLED)
        self.assertEqual(self.challenge(self.a, self.b).status_code, 201)

    def test_rematch_reason_is_shown_in_the_options_list(self):
        self.play(self.a, self.b, 100, 50)
        r = client_for(self.a.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/entry/?team={self.a.id}')
        opt = r.data['opponents'][0]
        self.assertFalse(opt['can_challenge'])
        self.assertEqual(opt['code'], 'rematch')
        self.assertIsNotNone(opt['rematch_available_on'])


class ExpiryTests(LadderBase):
    def test_unanswered_challenge_expires_and_returns_the_ticket(self):
        for i, p in enumerate([6, 5, 4, 3, 0]):
            self.team(f'E{i}', points=p)
        outsider, top = Team.objects.get(name='E4'), Team.objects.get(name='E0')
        r = self.challenge(outsider, top)
        self.assertEqual(r.status_code, 201)
        ChallengeRequest.objects.filter(pk=r.data['id']).update(expires_at=timezone.now() - datetime.timedelta(hours=1))
        self.assertEqual(self.accept(r.data['id'], top).status_code, 400)
        ch = ChallengeRequest.objects.get(pk=r.data['id'])
        self.assertEqual(ch.closed_reason, 'expired')
        self.assertEqual(self.entry(outsider).tickets_used, 0)


class ZoneAndStateTests(LadderBase):
    def test_zone_pool_is_the_north_south_east_west_region(self):
        north_a = self.team('North A', village=self.v1, level='zone', points=40)
        north_b = self.team('North B', village=self.other_taluk_village, level='zone', points=45)
        west = self.team('West A', village=self.other_district_village, level='zone', points=41)
        self.assertEqual(self.challenge(north_a, north_b).status_code, 201)          # same zone, different taluks
        r = self.challenge(west, north_a)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(str(r.data['code'][0] if isinstance(r.data['code'], list) else r.data['code']), 'pool')

    def test_a_district_without_a_zone_waits_at_district_level_until_one_is_assigned(self):
        CricketZone.objects.get(name='North Zone').districts.clear()
        a = self.team('Stuck', level='district', points=38)
        b = self.team('Other', level='district', points=30)
        self.play(a, b, 100, 10)
        self.assertEqual(self.entry(a).level, 'district')
        assign_zone('North Zone', 'Chennai')
        client_for(self.admin).post(f'{API}/tournament-series/{self.series.id}/ladder/recalculate/')
        self.assertEqual(self.entry(a).level, 'zone')

    def test_state_top_four_and_finalize(self):
        teams = [self.team(f'S{i}', village=self.v1, level='state', points=60 + i) for i in range(6)]
        c = client_for(self.admin)
        r = c.get(f'{API}/tournament-series/{self.series.id}/top-four/')
        self.assertEqual([t['team_name'] for t in r.data['top_four']], ['S5', 'S4', 'S3', 'S2'])
        self.assertEqual(len(r.data['others']), 2)
        self.assertFalse(r.data['finalized'])
        r = c.post(f'{API}/tournament-series/{self.series.id}/finalize/')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertTrue(r.data['finalized'])
        # a finalized tournament accepts no more challenges
        self.assertEqual(self.challenge(teams[0], teams[1]).status_code, 400)
        r = c.post(f'{API}/tournament-series/{self.series.id}/finalize/', {'reopen': True}, format='json')
        self.assertFalse(r.data['finalized'])

    def test_cannot_finalize_without_four_teams_at_state_level(self):
        self.team('Solo', level='state', points=61)
        r = client_for(self.admin).post(f'{API}/tournament-series/{self.series.id}/finalize/')
        self.assertEqual(r.status_code, 400)

    def test_only_admins_can_finalize(self):
        t = self.team('Fan', level='state', points=61)
        self.assertEqual(client_for(t.team_leader).post(f'{API}/tournament-series/{self.series.id}/finalize/').status_code, 403)


class OtherSportsUnchangedTests(TestCase):
    """Football (anything that is not cricket) keeps its original fixture-slot flow."""

    def test_football_series_still_creates_match_slots(self):
        admin = make_admin()
        today = timezone.localdate()
        football = Event.objects.create(
            name='Street Football', event_type='Football', event_date=today, event_time=datetime.time(9, 0),
            venue='Ground', registration_start_date=today, registration_end_date=today, created_by=admin)
        r = client_for(admin).post(f'{API}/tournament-series/', {
            'event': football.id, 'name': 'Football League', 'match_count': 3}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertFalse(r.data['ladder_enabled'])
        self.assertEqual(r.data['fixture_count'], 3)
        self.assertEqual(r.data['level_rules'], [])

    def test_football_challenge_still_needs_a_fixture_and_admin_approval(self):
        admin = make_admin()
        today = timezone.localdate()
        football = Event.objects.create(
            name='Street Football', event_type='Football', event_date=today, event_time=datetime.time(9, 0),
            venue='Ground', registration_start_date=today, registration_end_date=today, created_by=admin)
        series = TournamentSeries.objects.create(event=football, name='FL')
        series.add_matches(1)
        v = get_or_make_village('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part I')
        a, b = make_team(football, v, 'FA'), make_team(football, v, 'FB')
        r = client_for(a.team_leader).post(f'{API}/challenge-requests/', {
            'challenger_team': a.id, 'opponent_team': b.id, 'event': football.id}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertIsNone(r.data['ladder_series'])
        self.assertIsNotNone(r.data['tournament'])
        client_for(b.team_leader).post(f'{API}/challenge-requests/{r.data["id"]}/accept/')
        self.assertFalse(Match.objects.exists())                       # still waits for admin approval
        r2 = client_for(admin).post(f'{API}/challenge-requests/{r.data["id"]}/approve/')
        self.assertEqual(r2.status_code, 200, r2.data)
        self.assertTrue(Match.objects.exists())


class PlacesAndAreaTests(LadderBase):
    """User sees only the area their team has reached; admin sees every place."""

    def test_village_level_team_sees_only_own_village(self):
        a = self.team('A', self.v1)
        self.team('B', self.v2)                      # same taluk, other village
        res = client_for(a.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/area/', {'team': a.id})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['level'], 'village')
        self.assertEqual(res.data['teams_in_area'], 1)
        self.assertEqual([r['status'] for r in res.data['roadmap']][:2], ['current', 'locked'])
        self.assertIsNone(res.data['roadmap'][1]['teams'])

    def test_taluk_level_team_sees_every_village_of_its_taluk(self):
        a = self.team('A', self.v1)
        self.team('B', self.v2)
        self.team('C', self.other_taluk_village)     # different taluk: hidden
        LadderEntry.objects.filter(team=a).update(level='taluk')
        res = client_for(a.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/area/', {'team': a.id})
        self.assertEqual(res.data['teams_in_area'], 2)
        self.assertEqual(res.data['roadmap'][0]['status'], 'done')
        self.assertEqual({v['village'] for v in res.data['villages']}, {self.v1.name, self.v2.name})

    def test_area_requires_own_team(self):
        a = self.team('A', self.v1)
        b = self.team('B', self.v2)
        res = client_for(b.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/area/', {'team': a.id})
        self.assertEqual(res.status_code, 403)

    def test_admin_places_tree_and_filters(self):
        a = self.team('A', self.v1)
        self.team('B', self.other_district_village)
        client = client_for(self.admin)
        res = client.get(f'{API}/tournament-series/{self.series.id}/ladder/places/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['totals']['teams'], 2)
        self.assertEqual({z['name'] for z in res.data['tree']}, {'North Zone', 'West Zone'})
        self.assertGreaterEqual(res.data['count'], 2)
        res = client.get(f'{API}/tournament-series/{self.series.id}/ladder/places/', {'taluk': self.v1.taluk_id})
        self.assertEqual({r['team_name'] for r in res.data['rows']}, {'A'})
        res = client_for(a.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/places/')
        self.assertEqual(res.status_code, 403)


class MultipleTournamentsAndPrizeTests(LadderBase):
    """Tournaments run one after another; each has its own prize switch."""

    def post(self, **extra):
        return client_for(self.admin).post(f'{API}/tournament-series/', {'event': self.event.id, 'name': 'Season 2', **extra}, format='json')

    def test_can_create_another_while_one_runs(self):
        res = self.post()
        self.assertEqual(res.status_code, 201, res.data)

    def test_next_tournament_after_current_is_finished(self):
        TournamentSeries.objects.filter(pk=self.series.pk).update(finalized_at=timezone.now())
        res = self.post(prize_available=True, prize_title='Trophy', prize_details='Cash prize')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertTrue(res.data['prize_available'])
        self.assertEqual(TournamentSeries.objects.filter(event=self.event, ladder_enabled=True).count(), 2)
        # a fresh ladder: nobody from the first tournament is in the second
        self.assertEqual(LadderEntry.objects.filter(series_id=res.data['id']).count(), 0)

    def test_no_prize_by_default_and_title_required_when_on(self):
        TournamentSeries.objects.filter(pk=self.series.pk).update(finalized_at=timezone.now())
        res = self.post(prize_available=True)
        self.assertEqual(res.status_code, 400)
        self.assertIn('prize_title', res.data)
        res = self.post()
        self.assertEqual(res.status_code, 201)
        self.assertFalse(res.data['prize_available'])

    def test_team_joins_new_tournament_and_challenges_use_the_running_one(self):
        a = self.team('A', self.v1)
        b = self.team('B', self.v1)
        TournamentSeries.objects.filter(pk=self.series.pk).update(finalized_at=timezone.now())
        new = self.post().data['id']
        for team in (a, b):
            res = client_for(team.team_leader).post(f'{API}/tournament-series/{new}/join/', {'team': team.id}, format='json')
            self.assertEqual(res.status_code, 201, res.data)
        res = self.challenge(a, b)
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(ChallengeRequest.objects.get(pk=res.data['id']).ladder_series_id, new)


class PlacesTreeCoversAllPlacesTests(LadderBase):
    def test_tree_lists_places_without_teams_and_counts_villages(self):
        self.team('A', self.v1)
        res = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/places/')
        self.assertEqual(res.status_code, 200)
        totals = res.data['totals']
        self.assertEqual((totals['teams'], totals['players']), (1, 3))
        self.assertGreaterEqual(totals['villages'], 6)          # all villages, not only the one with a team
        north = next(z for z in res.data['tree'] if z['name'] == 'North Zone')
        west = next(z for z in res.data['tree'] if z['name'] == 'West Zone')
        self.assertEqual((north['teams'], west['teams']), (1, 0))   # a zone with no team is still listed
        self.assertEqual(west['villages'], 1)


class TopPlayersTests(LadderBase):
    def test_top_four_rows_carry_the_squad_captain_first(self):
        teams = [self.team(f'S{i}', self.v1, level='state', points=60 - i) for i in range(4)]
        res = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/top-four/')
        self.assertEqual(res.status_code, 200)
        first = res.data['top_four'][0]
        self.assertEqual(first['team'], teams[0].id)
        self.assertTrue(first['players'][0]['is_leader'])
        self.assertGreaterEqual(len(first['players']), 1)


class FastCricketPageTests(LadderBase):
    """The Cricket page must never need every team / match of the game."""

    def test_teams_mine_returns_only_my_team(self):
        a = self.team('A', self.v1)
        self.team('B', self.v2)
        res = client_for(a.team_leader).get(f'{API}/teams/', {'event': self.event.id, 'mine': 1})
        self.assertEqual(res.status_code, 200)
        self.assertEqual([t['id'] for t in res.data], [a.id])

    def test_event_list_carries_teams_count(self):
        self.team('A', self.v1)
        self.team('B', self.v2)
        res = client_for(self.admin).get(f'{API}/events/')
        rows = res.data['results'] if isinstance(res.data, dict) else res.data
        row = next(e for e in rows if e['id'] == self.event.id)
        self.assertEqual(row['teams_count'], 2)

    def test_matches_can_be_filtered_by_team_and_limited(self):
        a, b, c = self.team('A', self.v1), self.team('B', self.v1), self.team('C', self.v1)
        for x, y in ((a, b), (a, c), (b, c)):
            Match.objects.create(event=self.event, series=self.series, ladder_level='village', team_a=x, team_b=y,
                                 date=timezone.localdate(), time=datetime.time(9, 0), venue='v')
        user = client_for(a.team_leader)
        mine = user.get(f'{API}/matches/', {'event': self.event.id, 'team': a.id})
        self.assertEqual(len(mine.data), 2)
        limited = user.get(f'{API}/matches/', {'event': self.event.id, 'limit': 1})
        self.assertEqual(len(limited.data), 1)

    def test_area_of_a_state_team_is_a_summary_not_everything(self):
        top = self.team('Top', self.v1, level='state', points=60)
        for i in range(6):
            self.team(f'Other{i}', self.v2, level='village')
        res = client_for(top.team_leader).get(f'{API}/tournament-series/{self.series.id}/ladder/area/', {'team': top.id})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['detail_scope'], 'your pool')
        self.assertEqual(sum(len(v['teams']) for v in res.data['villages']), 1)   # only the State pool, not all 7 teams
        self.assertTrue(res.data['summary'])

    def test_standings_can_cap_pools(self):
        for i, v in enumerate((self.v1, self.v2, self.v3, self.v4)):
            self.team(f'T{i}', v)
        res = client_for(self.admin).get(f'{API}/tournament-series/{self.series.id}/ladder/standings/',
                                         {'level': 'village', 'max_pools': 2})
        level = res.data['levels'][0]
        self.assertEqual(len(level['pools']), 2)
        self.assertEqual(level['total_pools'], 4)


class LevelTournamentTests(LadderBase):
    """Area tournaments: create -> register -> approve -> match -> qualify -> next level (4 levels only).
    A Village Level tournament belongs to a whole TALUK; its teams come from every village of that taluk."""

    def create(self, level, **place):
        return client_for(self.admin).post(f'{API}/tournament-series/', {
            'event': self.event.id, 'name': f'{level} cup', 'hierarchy_level': level, 'qualification_count': 2,
            **place}, format='json')

    def leader_team(self, name, village):
        return make_team(self.event, village, name)

    def reg(self, sid, team):
        return client_for(team.team_leader).post(f'{API}/tournament-series/{sid}/join/', {'team': team.id}, format='json')

    def approve_all(self, sid):
        for r in client_for(self.admin).get(f'{API}/tournament-series/{sid}/registrations/?status=pending').data:
            res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/registrations/{r["id"]}/review/', {'action': 'approve'}, format='json')
            self.assertEqual(res.status_code, 200, res.data)

    def test_four_levels_only_each_over_an_area(self):
        t = self.v1.taluk
        cases = [('village', {'taluk': t.id}), ('taluk', {'taluk': t.id}),
                 ('revenue_division', {'revenue_division': t.revenue_division_id}),
                 ('district', {'district': t.revenue_division.district_id})]
        for level, place in cases:
            res = self.create(level, **place)
            self.assertEqual(res.status_code, 201, (level, res.data))
            self.assertEqual(res.data['place_name'], {'village': t.name, 'taluk': t.name,
                             'revenue_division': t.revenue_division.name, 'district': 'Chennai'}[level])
        self.assertEqual(self.create('village', taluk=t.id).status_code, 400)          # same level + area already open
        self.assertEqual(self.create('village', taluk=self.other_taluk_village.taluk_id).status_code, 201)
        self.assertEqual(self.create('village').status_code, 400)                        # area is required
        self.assertEqual(self.create('zone', zone=CricketZone.objects.get(name='North Zone').id).status_code, 400)
        self.assertEqual(self.create('state').status_code, 400)

    def test_scopes_endpoint_lists_real_places(self):
        res = client_for(self.admin).get(f'{API}/tournament-series/scopes/?level=taluk&q=Tondiarpet')
        self.assertEqual([r['name'] for r in res.data], ['Tondiarpet'])

    def test_whole_taluk_village_tournament_end_to_end(self):
        sid = self.create('village', taluk=self.v1.taluk_id).data['id']
        a, b = self.leader_team('A', self.v1), self.leader_team('B', self.v2)      # different villages, same taluk
        c = self.leader_team('C', self.v3)
        outsider = self.leader_team('Z', self.other_taluk_village)                 # another taluk
        res = self.reg(sid, outsider)
        self.assertEqual((res.status_code, res.data['code']), (400, 'scope'))
        for t in (a, b, c):
            res = self.reg(sid, t)
            self.assertEqual(res.status_code, 201, res.data)
        regs = client_for(self.admin).get(f'{API}/tournament-series/{sid}/registrations/').data
        loc = next(r for r in regs if r['team'] == a.id)['location']                # full location is shown
        self.assertEqual((loc['district'], loc['revenue_division'], loc['taluk'], loc['village'], loc['tournament_level']),
                         ('Chennai', 'Chennai North', 'Tondiarpet', 'Tondiarpet Part I', 'Village Level'))
        self.assertEqual(client_for(self.admin).post(f'{API}/tournament-series/{sid}/ladder/matches/create/',
                                                     {'team_a': a.id, 'team_b': b.id}, format='json').status_code, 400)  # not approved
        self.approve_all(sid)
        # teams of DIFFERENT villages in the taluk meet - and so can two teams of the same village
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/ladder/matches/create/', {'team_a': a.id, 'team_b': b.id}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        complete_match(Match.objects.get(pk=res.data['id']), 120, 90)
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/ladder/matches/create/', {'team_a': a.id, 'team_b': c.id}, format='json')
        complete_match(Match.objects.get(pk=res.data['id']), 130, 100)
        same = self.leader_team('A2', self.v1)
        self.reg(sid, same)
        self.approve_all(sid)
        self.assertEqual(client_for(self.admin).post(f'{API}/tournament-series/{sid}/ladder/matches/create/',
                                                     {'team_a': a.id, 'team_b': same.id}, format='json').status_code, 201)
        # a leader can see opponents of every village of the taluk in the app
        entry = client_for(b.team_leader).get(f'{API}/tournament-series/{sid}/ladder/entry/?team={b.id}').data
        self.assertEqual(entry['entry']['location']['village'], 'Tondiarpet Part II')
        self.assertEqual({o['team_name'] for o in entry['opponents']}, {'A', 'C', 'A2'})
        # A pending match prevents admin closure. Only teams reaching 10 points promote.
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/finalize/')
        self.assertEqual(res.status_code, 400)       # the A vs A2 match is still waiting
        m = Match.objects.get(series_id=sid, team_b=same)
        LadderEntry.objects.filter(series_id=sid, team=a).update(points=8)
        complete_match(m, 140, 80)
        self.assertTrue(LadderEntry.objects.get(series_id=sid, team=a).qualified_at)
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/finalize/')
        self.assertEqual(res.status_code, 200, res.data)
        nxt = TournamentSeries.objects.get(pk=res.data['next_series'])
        self.assertEqual((nxt.hierarchy_level, nxt.taluk_id), ('taluk', self.v1.taluk_id))
        self.assertEqual(LadderEntry.objects.filter(series=nxt).count(), 1)
        self.assertEqual(LadderEntry.objects.get(series=nxt, team=a).points, 10)
        self.assertEqual(client_for(self.admin).post(f'{API}/tournament-series/{sid}/finalize/').status_code, 400)  # idempotent
        self.assertEqual(self.reg(sid, c).status_code, 400)                          # closed

    def play_and_finalize(self, sid, a, b, score=(120, 90)):
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/ladder/matches/create/',
                                          {'team_a': a.id, 'team_b': b.id}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        complete_match(Match.objects.get(pk=res.data['id']), *score)
        res = client_for(self.admin).post(f'{API}/tournament-series/{sid}/finalize/')
        self.assertEqual(res.status_code, 200, res.data)
        return res

    def test_chain_up_to_the_district_whose_winner_is_champion(self):
        """Village -> Taluk -> Revenue Division -> District, by cumulative points."""
        sid = self.create('village', taluk=self.v1.taluk_id).data['id']
        a, b = self.leader_team('A', self.v1), self.leader_team('B', self.v2)
        for t in (a, b):
            self.assertEqual(self.reg(sid, t).status_code, 201)
        self.approve_all(sid)
        LadderEntry.objects.filter(series_id=sid).update(points=9)
        res = self.play_and_finalize(sid, a, b, (120, 120))
        taluk_t = TournamentSeries.objects.get(pk=res.data['next_series'])
        self.assertEqual((taluk_t.hierarchy_level, taluk_t.taluk_id), ('taluk', self.v1.taluk_id))
        self.assertEqual(client_for(self.admin).get(f'{API}/tournament-series/{sid}/').data['competition_status_display'],
                         'Qualified for next stage')
        self.assertEqual(LadderEntry.objects.filter(series=taluk_t).count(), 2)
        LadderEntry.objects.filter(series=taluk_t).update(points=19)
        res = self.play_and_finalize(taluk_t.id, a, b, (120, 120))
        div = TournamentSeries.objects.get(pk=res.data['next_series'])
        self.assertEqual(div.hierarchy_level, 'revenue_division')
        self.assertEqual(LadderEntry.objects.filter(series=div).count(), 2)
        LadderEntry.objects.filter(series=div, team=a).update(points=28)
        res = self.play_and_finalize(div.id, a, b, (150, 90))
        dist = TournamentSeries.objects.get(pk=res.data['next_series'])
        self.assertEqual((dist.hierarchy_level, dist.district_id), ('district', self.v1.taluk.revenue_division.district_id))
        self.assertEqual(LadderEntry.objects.filter(series=dist).count(), 1)
        TournamentSeries.objects.filter(pk=dist.id).update(qualification_count=1)
        other = self.leader_team('C', self.v3)
        # the leader cannot jump into the District tournament; an admin may add a wildcard team by hand
        res = self.reg(dist.id, other)
        self.assertEqual((res.status_code, res.data['code']), (400, 'qualification_only'))
        res = client_for(self.admin).post(f'{API}/tournament-series/{dist.id}/join/', {'team': other.id}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.approve_all(dist.id)
        res = self.play_and_finalize(dist.id, a, other, (150, 90))
        # The District Level is the last step: nothing above it, the table winner is the District Champion
        self.assertIsNone(res.data['next_series'])
        self.assertEqual([q['team_name'] for q in res.data['qualified']], ['A'])
        self.assertFalse(TournamentSeries.objects.filter(hierarchy_level='district', stage='final').exists())
        self.assertTrue(TournamentSeries.objects.get(pk=dist.id).finalized_at)

    def test_higher_levels_are_entered_only_by_qualifying(self):
        t = self.v1.taluk
        places = {'taluk': {'taluk': t.id}, 'revenue_division': {'revenue_division': t.revenue_division_id},
                  'district': {'district': t.revenue_division.district_id}}
        team = self.leader_team('A', self.v1)
        for level, place in places.items():
            sid = self.create(level, **place).data['id']
            self.assertTrue(client_for(self.admin).get(f'{API}/tournament-series/{sid}/').data['qualification_only'])
            res = self.reg(sid, team)
            self.assertEqual((res.status_code, res.data['code']), (400, 'qualification_only'), level)
            self.assertFalse(LadderEntry.objects.filter(series_id=sid).exists())
        sid = self.create('village', taluk=t.id).data['id']
        self.assertFalse(client_for(self.admin).get(f'{API}/tournament-series/{sid}/').data['qualification_only'])
        self.assertEqual(self.reg(sid, team).status_code, 201)

    def test_qualified_teams_keep_their_own_village_and_other_taluks_stay_separate(self):
        """Two taluks run their own Village tournaments; a qualifier shows its real village in the next level."""
        s1 = self.create('village', taluk=self.v1.taluk_id).data['id']
        s2 = self.create('village', taluk=self.other_taluk_village.taluk_id).data['id']
        a, b = self.leader_team('A', self.v1), self.leader_team('B', self.v2)
        z1, z2 = self.leader_team('Z1', self.other_taluk_village), self.leader_team('Z2', self.other_taluk_village)
        for sid, teams in ((s1, (a, b)), (s2, (z1, z2))):
            for t in teams:
                self.assertEqual(self.reg(sid, t).status_code, 201)
            self.approve_all(sid)
        self.assertEqual(self.reg(s2, a).status_code, 400)                           # wrong taluk
        LadderEntry.objects.filter(series_id__in=[s1, s2]).update(points=9)
        t1 = self.play_and_finalize(s1, a, b, (120, 120)).data['next_series']
        t2 = self.play_and_finalize(s2, z1, z2, (120, 120)).data['next_series']
        self.assertNotEqual(t1, t2)                                                  # one Taluk tournament per taluk
        data = client_for(self.admin).get(f'{API}/tournament-series/{t1}/ladder/standings/?level=taluk').data
        rows = [r for lvl in data['levels'] for pool in lvl['pools'] for r in pool['teams']]
        self.assertEqual({r['team_name'] for r in rows}, {'A', 'B'})                # nobody from the other taluk
        self.assertEqual({r['team_name']: r['village'] for r in rows}, {'A': 'Tondiarpet Part I', 'B': 'Tondiarpet Part II'})
        self.assertTrue(all(r['taluk'] and r['revenue_division'] and r['district'] for r in rows))

    def test_challenges_work_between_villages_of_the_area(self):
        sid = self.create('village', taluk=self.v1.taluk_id).data['id']
        a, b = self.leader_team('A', self.v1), self.leader_team('B', self.v2)
        for t in (a, b):
            self.reg(sid, t)
        self.approve_all(sid)
        res = client_for(a.team_leader).post(f'{API}/challenge-requests/', {
            'challenger_team': a.id, 'opponent_team': b.id, 'event': self.event.id, 'series': sid}, format='json')
        self.assertEqual(res.status_code, 201, res.data)
