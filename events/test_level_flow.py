"""Village -> Taluk -> Revenue Division -> District: automatic Top 4 qualification, taluk scoping, structure API."""
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from events import level_tournaments as lt
from events.cricket_data_check import verify
from events.ladder_testkit import get_or_make_village, make_admin, make_event, make_team
from events.models import LadderEntry, Match, TournamentQualification, TournamentSeries

MARKER = 'Villupuram District Cricket Championship 2026'
LAYOUT = {'Villupuram Division': ['Taluk A', 'Taluk B'], 'Tindivanam Division': ['Taluk C', 'Taluk D']}


@override_settings(ALLOWED_HOSTS=['testserver', 'localhost'])
class LevelFlowTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for division, taluks in LAYOUT.items():
            for taluk in taluks:
                for i in range(16):
                    get_or_make_village('Villupuram', division, taluk, f'{taluk[-1]}village{i:02d}')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)

    def test_every_level_closes_by_itself_when_its_round_robin_is_complete(self):
        closed = []
        real = lt.maybe_auto_qualify

        def spy(series):
            out = real(series)
            if out:
                closed.append(TournamentSeries.objects.get(pk=series.pk).hierarchy_level)
            return out
        from unittest import mock
        with mock.patch.object(lt, 'maybe_auto_qualify', side_effect=spy), \
                mock.patch('events.ladder.transaction.on_commit', side_effect=lambda fn: fn()):   # run the hook right away
            call_command('seed_villupuram_cricket', verbosity=0)
        self.assertEqual(sorted(closed), ['district'] + ['revenue_division'] * 2 + ['taluk'] * 4 + ['village'] * 4)
        issues, stats = verify(self.event.id, MARKER)
        self.assertEqual(issues, [])
        self.assertEqual(stats['qualifications'], 4 * 4 + 4 * 4 + 2 * 4)         # Top 4 at village, taluk, division level

    def test_a_level_waits_for_the_levels_below_and_for_its_own_matches(self):
        call_command('seed_villupuram_cricket', '--stop-at', 'village', verbosity=0)      # played, nothing closed
        lt.AUTO_QUALIFY = True
        villages = list(TournamentSeries.objects.filter(description=MARKER, hierarchy_level='village').order_by('id'))
        self.assertTrue(all(not s.finalized_at for s in villages))
        self.assertIsNotNone(lt.maybe_auto_qualify(villages[0]))                          # complete table -> closes
        taluk = TournamentSeries.objects.get(pk=villages[0].pk).next_series
        self.assertEqual(taluk.hierarchy_level, 'taluk')
        self.assertEqual(LadderEntry.objects.filter(series=taluk).count(), 4)
        self.assertIsNone(lt.maybe_auto_qualify(taluk))                                    # nobody has played yet
        self.assertFalse(TournamentSeries.objects.get(pk=taluk.pk).finalized_at)
        # a revenue-division table can not close while a taluk of it is still open
        self.assertTrue(lt.lower_levels_open(TournamentSeries(hierarchy_level='revenue_division', event_id=self.event.id,
                        revenue_division_id=villages[0].taluk.revenue_division_id)).exists())

    def test_only_the_teams_of_a_taluk_enter_its_village_tournament(self):
        call_command('seed_villupuram_cricket', '--stop-at', 'village', verbosity=0)
        a = TournamentSeries.objects.get(description=MARKER, hierarchy_level='village', name__startswith='Taluk A')
        other = get_or_make_village('Villupuram', 'Tindivanam Division', 'Taluk C', 'Cextra')
        outsider = make_team(self.event, other, 'Outsider FC')
        with self.assertRaises(lt.LevelError) as cm:
            lt.register_team(a, outsider, outsider.team_leader)
        self.assertEqual(cm.exception.code, 'scope')

    def test_structure_api_shows_the_hierarchy_and_qualified_teams(self):
        call_command('seed_villupuram_cricket', verbosity=0)
        c = APIClient(HTTP_HOST='localhost')
        c.force_authenticate(self.admin)
        res = c.get('/api/events/tournament-structure/')
        self.assertEqual(res.status_code, 200)
        d = res.data
        self.assertEqual([f['level'] for f in d['flow']], ['village', 'taluk', 'revenue_division', 'district'])
        self.assertEqual((d['totals']['revenue_divisions'], d['totals']['taluks']), (2, 4))
        self.assertEqual([x['taluk_count'] for x in d['divisions']], [2, 2])
        for div in d['divisions']:
            self.assertEqual(div['level']['status'], 'closed')
            self.assertEqual(len(div['level']['qualified']), 4)
            for t in div['taluks']:
                self.assertEqual((t['village_level']['teams'], t['village_level']['status']), (12, 'closed'))
                self.assertEqual(len(t['village_level']['qualified']), 4)
                self.assertEqual(len(t['taluk_level']['qualified']), 4)
        self.assertEqual(d['district_level']['teams'], 8)
        self.assertIsNotNone(d['champion'])
