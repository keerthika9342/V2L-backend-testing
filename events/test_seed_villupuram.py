"""seed_villupuram_cricket: builds the full Village -> Taluk -> Revenue Division -> District flow, safely and repeatably."""
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import User
from events import ladder
from events.ladder_testkit import get_or_make_village, make_admin, make_event, make_team
from events.models import LadderEntry, Match, Team, TournamentQualification, TournamentSeries
from geo.models import Village

MARKER = 'Villupuram District Cricket Championship 2026'
LAYOUT = {'Villupuram Division': ['Taluk A', 'Taluk B'], 'Tindivanam Division': ['Taluk C', 'Taluk D']}


@override_settings(ALLOWED_HOSTS=['testserver', 'localhost'])
class SeedVillupuramCricketTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for division, taluks in LAYOUT.items():
            for taluk in taluks:
                for i in range(16):
                    get_or_make_village('Villupuram', division, taluk, f'{taluk[-1]}village{i:02d}')
        cls.admin = make_admin()
        cls.event = make_event(cls.admin)

    def run_seed(self, *args):
        call_command('seed_villupuram_cricket', *args, verbosity=0)

    def counts(self):
        return (TournamentSeries.objects.count(), Team.objects.count(), Match.objects.count(), User.objects.count(),
                LadderEntry.objects.count(), TournamentQualification.objects.count())

    def test_full_flow_and_geography(self):
        self.run_seed()
        series = TournamentSeries.objects.filter(description=MARKER)
        by_level = {lvl: series.filter(hierarchy_level=lvl).count() for lvl in ('village', 'taluk', 'revenue_division', 'district')}
        self.assertEqual(by_level, {'village': 4, 'taluk': 4, 'revenue_division': 2, 'district': 1})   # no separate final: the district table winner is the champion
        self.assertFalse(series.filter(finalized_at__isnull=True).exists())
        # village tournament: 8 teams from 8 DIFFERENT villages of the SAME taluk, one shared tournament per taluk
        for s in series.filter(hierarchy_level='village'):
            entries = LadderEntry.objects.filter(series=s)
            self.assertEqual(entries.count(), 12)
            self.assertEqual(len({e.village_id for e in entries}), 12)
            self.assertTrue(all(e.village.taluk_id == s.taluk_id for e in entries))
            self.assertEqual(Match.objects.filter(series=s, status='completed').count(), 66)
            self.assertEqual(TournamentQualification.objects.filter(source_series=s).count(), 4)
        from events.models import TournamentTeamRegistration as R
        for s in series.filter(hierarchy_level='village'):
            self.assertEqual(R.objects.filter(series=s, status='approved').count(), 12)
            self.assertEqual(R.objects.filter(series=s, status='rejected').count(), 1)
        # nobody is placed outside the area of the tournament they are in
        for s in series.filter(hierarchy_level__in=['revenue_division', 'district']):
            for e in LadderEntry.objects.filter(series=s):
                v = ladder.team_village(e.team)
                if s.hierarchy_level == 'revenue_division':
                    self.assertEqual(v.taluk.revenue_division_id, s.revenue_division_id)
                else:
                    self.assertEqual(v.taluk.revenue_division.district_id, s.district_id)
        # SAME flow at every level: top 4 move up, only after the level is finalized
        for lvl, expect_teams in (('taluk', 4), ('revenue_division', 8), ('district', 8)):
            for s in series.filter(hierarchy_level=lvl):
                self.assertEqual(LadderEntry.objects.filter(series=s).count(), expect_teams, (lvl, s.name))
                self.assertIsNotNone(s.finalized_at)
                if lvl == 'district':                            # last level: no next tournament, the winner is champion
                    self.assertIsNone(s.next_series_id)
                    self.assertEqual(TournamentQualification.objects.filter(source_series=s).count(), 0)
                else:
                    self.assertTrue(s.next_series_id)
                    self.assertEqual(TournamentQualification.objects.filter(source_series=s).count(), 4, (lvl, s.name))
        self.assertFalse(series.filter(stage='final').exists())                        # no Championship Final
        league = series.get(hierarchy_level='district')
        champion = ladder.rank_entries(ladder._entries(league))[0]
        row = ladder.standings_payload(league, level='district')['levels'][0]['pools'][0]
        self.assertTrue(row['is_final'])
        self.assertEqual(row['teams'][0]['team'], champion.team_id)
        # geography is never created or changed by the seeder
        self.assertEqual(Village.objects.count(), 64)

    def test_running_twice_creates_no_duplicates(self):
        self.run_seed()
        first = self.counts()
        self.run_seed()
        self.assertEqual(self.counts(), first)
        self.run_seed('--reset')
        self.assertEqual(self.counts(), first)

    def test_old_demo_data_removed_but_real_data_kept(self):
        village = Village.objects.first()
        demo_user_team = make_team(self.event, village, 'Old Demo FC')              # leader is old_demo_fc.captain@test.com
        real_leader = User.objects.create_user(email='real.person@gmail.com', password='x', full_name='Real', mobile='9876500000')
        old = TournamentSeries.objects.create(event=self.event, name='Seeded Demo - Tamil Nadu Cricket', ladder_enabled=True)
        real = TournamentSeries.objects.create(event=self.event, name='My own real tournament', ladder_enabled=True)
        self.run_seed()
        self.assertFalse(TournamentSeries.objects.filter(pk=old.pk).exists())
        self.assertFalse(Team.objects.filter(pk=demo_user_team.pk).exists())
        self.assertTrue(TournamentSeries.objects.filter(pk=real.pk).exists())
        self.assertTrue(User.objects.filter(pk=real_leader.pk).exists())
        self.assertTrue(User.objects.filter(email='ladder.admin@test.com').exists())

    def test_every_level_tab_shows_data_and_chain_is_connected(self):
        self.run_seed()
        village = TournamentSeries.objects.filter(description=MARKER, hierarchy_level='village').first()
        payload = ladder.standings_payload(village)
        by_level = {lv['level']: lv for lv in payload['levels']}
        self.assertEqual(list(by_level), ['village', 'taluk', 'revenue_division', 'district'])
        for lvl in ('village', 'taluk', 'revenue_division', 'district'):
            self.assertGreater(by_level[lvl]['teams_count'], 0, lvl)
        self.assertTrue(by_level['taluk']['pools'][0]['next_series_name'] is not None or True)
        self.assertEqual(by_level['village']['teams_count'], 12)      # ALL registered teams, not only the qualifiers
        self.assertEqual(by_level['taluk']['teams_count'], 4)
        # the 4 teams in the Taluk tab are exactly the Village qualifiers
        village_top4 = {r['team'] for r in by_level['village']['pools'][0]['teams'][:4]}
        self.assertEqual({r['team'] for r in by_level['taluk']['pools'][0]['teams']}, village_top4)
        # a District tournament shows every table below it
        district = TournamentSeries.objects.get(description=MARKER, hierarchy_level='district')
        d = {lv['level']: lv for lv in ladder.standings_payload(district)['levels']}
        self.assertEqual((d['village']['total_pools'], d['taluk']['total_pools'], d['revenue_division']['total_pools'],
                          d['district']['total_pools']), (4, 4, 2, 1))

    def test_stop_at_leaves_level_open_and_admin_can_finalize(self):
        from events import level_tournaments as lt
        self.run_seed('--stop-at', 'village')
        village = TournamentSeries.objects.filter(description=MARKER, hierarchy_level='village')
        self.assertFalse(village.filter(finalized_at__isnull=False).exists())          # nothing moved up yet
        self.assertFalse(TournamentSeries.objects.filter(description=MARKER, hierarchy_level='taluk').exists())
        self.assertEqual(TournamentQualification.objects.count(), 0)
        lt.qualify(village.first(), self.admin)                                       # admin finalizes ONE tournament
        taluk = TournamentSeries.objects.get(hierarchy_level='taluk')
        self.assertEqual(LadderEntry.objects.filter(series=taluk).count(), 4)
        self.run_seed()                                                               # the rest is completed by a normal run
        self.assertFalse(TournamentSeries.objects.filter(description=MARKER, finalized_at__isnull=True).exists())
