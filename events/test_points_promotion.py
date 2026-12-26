"""Regression tests for the four-level cricket points ladder."""
import datetime
from django.test import TestCase, override_settings
from django.utils import timezone
from . import ladder, level_tournaments as lt
from .ladder_testkit import get_or_make_village, make_admin, make_event, make_team
from .models import LadderEntry, Match, TournamentQualification, TournamentSeries, ChallengeRequest


@override_settings(DEVELOPMENT_MODE=True)
class PointsPromotionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.village = get_or_make_village('Chennai', 'North', 'Test Taluk', 'Test Village')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)
        cls.series = TournamentSeries.objects.create(event=cls.event, name='Village Cup', ladder_enabled=True,
            hierarchy_level='village', taluk=cls.village.taluk, qualification_count=2, ticket_limit=1)
        cls.teams = [make_team(cls.event, cls.village, f'Points Team {i}') for i in range(6)]
        for i, team in enumerate(cls.teams):
            LadderEntry.objects.create(series=cls.series, team=team, village=cls.village, level='village', points=8-i)

    def entry(self, series, team):
        return LadderEntry.objects.get(series=series, team=team)

    def test_result_promotes_immediately_and_is_idempotent(self):
        a, b = self.teams[:2]
        match = Match.objects.create(event=self.event, series=self.series, ladder_level='village',
            team_a=a, team_b=b, date=timezone.localdate(), time=datetime.time(9), venue='Test ground',
            status=Match.STATUS_COMPLETED, team_a_score=30, team_b_score=20)
        ladder.apply_match_result(match)
        self.series.refresh_from_db()
        target = self.series.next_series
        self.assertEqual(target.hierarchy_level, 'taluk')
        self.assertEqual(self.entry(target, a).points, 10)
        self.assertEqual(self.entry(target, a).played, 0)
        self.assertTrue(self.entry(self.series, a).qualified_at)
        self.assertFalse(self.series.finalized_at)
        self.assertEqual(ladder.opponent_options(self.series, a), [])
        self.assertEqual(ladder.evaluate_challenge(self.series, b, a).code, 'promoted')
        self.assertEqual(ladder.my_entry_payload(self.series, a)['promoted_to_series'], target.pk)
        self.assertEqual(ladder.my_entry_payload(target, a)['location_id'], target.pk)
        ladder.apply_match_result(match)
        self.assertEqual(self.entry(target, a).points, 10)
        self.assertEqual(TournamentQualification.objects.filter(team=a).count(), 1)
        self.assertEqual(TournamentQualification.objects.get(team=a).source_match_id, match.pk)

    def test_cumulative_thresholds_and_no_top_four_qualification_limit(self):
        a = self.teams[-1]
        self.entry(self.series, a).save()
        LadderEntry.objects.filter(series=self.series, team=a).update(points=12)
        self.assertEqual(ladder.recalculate(self.series), 1)
        self.series.refresh_from_db()
        taluk = self.series.next_series
        self.assertEqual(self.entry(taluk, a).points, 12)
        LadderEntry.objects.filter(series=taluk, team=a).update(points=19)
        self.assertEqual(ladder.recalculate(taluk), 0)
        LadderEntry.objects.filter(series=taluk, team=a).update(points=20)
        self.assertEqual(ladder.recalculate(taluk), 1)
        taluk.refresh_from_db()
        div = taluk.next_series
        self.assertEqual(self.entry(div, a).points, 20)
        LadderEntry.objects.filter(series=div, team=a).update(points=31)
        self.assertEqual(ladder.recalculate(div), 1)
        div.refresh_from_db()
        district = div.next_series
        self.assertEqual(district.hierarchy_level, 'district')
        self.assertEqual(self.entry(district, a).points, 31)
        self.assertEqual(ladder.recalculate(district), 0)
        self.assertIsNone(ladder.my_entry_payload(district, a)['next_level'])

    def test_ticket_only_for_bottom_to_top_four_and_refund(self):
        a, b, c, d, e, f = self.teams
        self.assertTrue(ladder.evaluate_challenge(self.series, e, d, check_squad=False).ticket_required)
        self.assertFalse(ladder.evaluate_challenge(self.series, e, f, check_squad=False).ticket_required)
        self.assertFalse(ladder.evaluate_challenge(self.series, d, e, check_squad=False).ticket_required)
        request = ladder.create_challenge(self.series, e, d, e.team_leader)
        self.assertTrue(request.ticket_consumed)
        self.assertEqual(ladder.ticket_info(self.series, self.entry(self.series, e))['remaining'], 0)
        ladder.decline_challenge(request.pk, d.team_leader)
        self.assertEqual(ladder.ticket_info(self.series, self.entry(self.series, e))['remaining'], 1)
        LadderEntry.objects.filter(series=self.series, team=a).update(points=10)
        ladder.recalculate(self.series)
        self.assertTrue(ladder.is_top_four(self.series, ladder.rank_in_pool(self.entry(self.series, e))[0]))
        self.assertFalse(ladder.evaluate_challenge(self.series, e, d, check_squad=False).ticket_required)

    def test_close_does_not_promote_below_target(self):
        result = lt.qualify(self.series, self.admin)
        self.assertEqual(result['qualified'], [])
        self.assertFalse(TournamentQualification.objects.filter(source_series=self.series).exists())

    def test_default_ticket_limit_is_finite_for_area_only(self):
        self.series.ticket_limit = None
        self.assertEqual(ladder.ticket_info(self.series, self.entry(self.series, self.teams[0]))['remaining'], 3)
        self.series.hierarchy_level = ''
        self.assertTrue(ladder.ticket_info(self.series, self.entry(self.series, self.teams[0]))['unlimited'])
