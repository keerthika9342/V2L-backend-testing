"""Seed one complete Villupuram District cricket championship (Village -> Taluk -> Revenue Division -> District).

    python manage.py seed_villupuram_cricket                 # clean old demo data, then build (safe to run again)
    python manage.py seed_villupuram_cricket --reset         # remove this championship first, then rebuild it
    python manage.py seed_villupuram_cricket --keep-old-demo # do not clean the old demo tournaments / users
    python manage.py seed_villupuram_cricket --dry-run       # show what would be removed / built, change nothing

Everything is built through the same service functions the APIs use (registration -> admin approval ->
fixtures -> completed matches -> points table -> qualification), on the REAL District -> Revenue Division ->
Taluk -> Village rows already in your database (the command never creates or edits geography).

  Village Level   one tournament per taluk; teams from 12 different villages of that taluk play each other
                  (matches between active teams).  Teams reaching 10 cumulative points qualify.
  Taluk Level     qualified teams play until reaching 20 cumulative points.
  Revenue Div.    qualified teams play until reaching 30 cumulative points.
  District Level  the division qualifiers play a round robin.  The table winner is the District Champion.
  Teams move up immediately when eligible. The command closes the lower levels after playing active teams.

Cleaning (default, scoped - never touches geography, real users, or tournaments this command did not create):
  * the old demo tournaments: "Seeded Demo - Tamil Nadu Cricket", the earlier Viluppuram test flow, and
    "Seed demo event for ..." events from seed_demo_data;
  * teams led by demo users (@test.com demo teams, @vptest.com, seed.*@v2l.local) and those demo users
    (admins and the admin1@test.com / leader1@test.com ... simple login accounts are kept).

Seeded users: *@villupuram-cricket.in, password Test@1234.
"""
from __future__ import annotations

import datetime
import itertools
import random
import re

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError

from accounts.models import User
from events import ladder, level_tournaments as lt, seed_scorecards
from events.ladder_testkit import PASSWORD, complete_match, make_admin, make_event, next_mobile, slug
from events.models import (
    ChallengeRequest, Event, LadderEntry, Match, Team, TeamMember, TournamentQualification, TournamentSeries,
    TournamentTeamRegistration,
)
from geo.models import Area, District, Taluk, Village

MARKER = 'Villupuram District Cricket Championship 2026'
SEED_DOMAIN = '@villupuram-cricket.in'
OVERS = 10
TEAMS_PER_TALUK = 12
VILLAGE_QUALIFIERS = 4
QUALIFIERS = {'village': 4, 'taluk': 4, 'revenue_division': 4, 'district': 1}   # top N move up from each level
SUFFIXES = ['Warriors', 'Royals', 'Strikers', 'Lions', 'Eagles', 'Super Kings', 'Thunders', 'Champions',
            'Titans', 'Blasters', 'Heroes', 'Panthers']

# --- old demo data this command may remove -------------------------------------------------------------------
OLD_SERIES_NAMES = ['Seeded Demo - Tamil Nadu Cricket']
OLD_SERIES_DESCRIPTIONS = ['Viluppuram level-tournament test flow']
OLD_EVENT_DESCRIPTION_PREFIX = 'Seed demo event for'
OLD_EMAIL_SUFFIXES = ['@test.com', '@vptest.com']
OLD_EMAIL_PREFIXES = ['seed.']
KEEP_EMAIL_REGEX = r'^((admin|leader|member|beneficiary)[0-9]+@test\.com|ladder\.admin@test\.com)$'

FIRST = ['Arun', 'Karthik', 'Vignesh', 'Surya', 'Prakash', 'Manikandan', 'Dinesh', 'Gokul', 'Harish', 'Naveen',
         'Sathish', 'Ramesh', 'Vijay', 'Murugan', 'Bharath', 'Ajith', 'Santhosh', 'Pandian', 'Elango', 'Kumaresan',
         'Saravanan', 'Mohan', 'Balaji', 'Selvam', 'Tamilselvan', 'Lokesh', 'Venkatesh', 'Ashok', 'Rajkumar', 'Yuvaraj',
         'Jeeva', 'Siva', 'Hari', 'Kannan', 'Anbu', 'Mukesh', 'Deepak', 'Gowtham', 'Naresh', 'Sakthivel']
INITIAL = ['S', 'K', 'M', 'R', 'P', 'V', 'A', 'G', 'T', 'N', 'D', 'B']
# 11 playing slots (captain first) + 4 substitutes; every side has at least five bowling options.
PLAYER_POSITIONS = ['Batsman', 'Batsman', 'Batsman', 'All-Rounder', 'Batsman', 'All-Rounder', 'All-Rounder',
                    'Bowler', 'Bowler', 'Bowler', 'Bowler']
SUB_POSITIONS = ['Batsman', 'Bowler', 'All-Rounder', 'Bowler']

# Schedule (all in the past, so every match is genuinely finished).
VILLAGE_START = datetime.date(2026, 7, 20)
TALUK_START = datetime.date(2026, 8, 10)
DIVISION_START = datetime.date(2026, 8, 20)
DISTRICT_START = datetime.date(2026, 9, 28)


class Command(BaseCommand):
    help = 'Replace old demo cricket data with a complete, realistic Villupuram District championship.'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='Remove this championship (not other data) and rebuild it.')
        parser.add_argument('--keep-old-demo', action='store_true', help='Skip cleaning the old demo tournaments/users.')
        parser.add_argument('--remove-legacy-tournaments', action='store_true',
                            help='Also delete every OTHER tournament of the cricket event (e.g. "Tindivanam Village Tournament", '
                                 '"Tamil Nadu Cricket Championship") with its matches/points. Teams and users are kept.')
        parser.add_argument('--stop-at', choices=['village', 'taluk', 'revenue_division', 'district'],
                            help='Build and play everything up to and including this level but leave that level OPEN '
                                 '(not finalized), so you can inspect promotions before closing that level.')
        parser.add_argument('--dry-run', action='store_true', help='Report what would be removed and built; change nothing.')

    # ------------------------------------------------------------------
    def handle(self, *args, **opts):
        self.district = self._district()
        self.admin_user = None
        self.event = Event.objects.filter(event_type__iexact='Cricket').order_by('id').first()
        divisions = self.district.revenue_divisions.filter(is_active=True)
        self.taluks = list(Taluk.objects.filter(revenue_division__district=self.district, is_active=True)
                           .select_related('revenue_division').order_by('revenue_division__name', 'name'))
        self._report_geography(divisions)
        if opts['dry_run']:
            self._dry_run(opts)
            return
        self.admin_user = (self.event.created_by if self.event and self.event.created_by_id else None) or make_admin()
        if self.event is None:
            self.event = make_event(self.admin_user)
        self.actor = self.admin_user
        self.pw_hash = make_password(PASSWORD)           # hash once; 1,200+ users would otherwise take minutes
        if opts['reset']:
            self._remove_championship()
        if not opts['keep_old_demo']:
            self._remove_old_demo()
        if opts['remove_legacy_tournaments']:
            self._remove_legacy_series()
        self.made = {'teams': 0, 'users': 0, 'matches': 0}
        self.stop_at = opts['stop_at']
        old_auto = lt.AUTO_QUALIFY
        lt.AUTO_QUALIFY = not self.stop_at        # District auto-finalization only
        self.final_series = []
        try:
            self._build()
            self._summary()
            self._verify()
        finally:
            lt.AUTO_QUALIFY = old_auto

    # ------------------------------------------------------------------ geography
    def _district(self):
        district = (District.objects.filter(state__name__iexact='Tamil Nadu', name__in=['Villupuram', 'Viluppuram', 'Vilupuram'])
                    .order_by('id').first())
        if district is None:
            raise CommandError('Villupuram district not found in the geography tables. Run: python manage.py seed_viluppuram')
        return district

    def _report_geography(self, divisions):
        self.stdout.write(f'District: {self.district.name} - {divisions.count()} revenue divisions, {len(self.taluks)} taluks')
        for division in divisions.order_by('name'):
            parts = []
            for t in (t for t in self.taluks if t.revenue_division_id == division.id):
                parts.append(f'{t.name} ({Village.objects.filter(taluk=t).count()} villages)')
            self.stdout.write(f'  {division.name}: ' + ', '.join(parts))
        if not self.taluks:
            raise CommandError('The district has no taluks. Run: python manage.py seed_viluppuram')

    # ------------------------------------------------------------------ cleaning
    def _old_demo_querysets(self):
        event = self.event
        series = TournamentSeries.objects.none()
        if event:
            series = TournamentSeries.objects.filter(
                event=event).filter(Q(name__in=OLD_SERIES_NAMES) | Q(description__in=OLD_SERIES_DESCRIPTIONS))
        email_q = Q()
        for s in OLD_EMAIL_SUFFIXES:
            email_q |= Q(email__iendswith=s)
        for p in OLD_EMAIL_PREFIXES:
            email_q |= Q(email__istartswith=p)
        keep = Q(role__in=[User.ADMIN, User.SUPER_ADMIN]) | Q(is_superuser=True) | Q(email__iregex=KEEP_EMAIL_REGEX)
        users = list(User.objects.filter(email_q).exclude(keep).values_list('id', flat=True))
        old_events = Event.objects.filter(description__startswith=OLD_EVENT_DESCRIPTION_PREFIX)
        return series, users, old_events

    def _dry_run(self, opts):
        series, users, old_events = self._old_demo_querysets()
        mine = TournamentSeries.objects.filter(description=MARKER)
        self.stdout.write('\nDRY RUN - nothing is changed.')
        self.stdout.write(f'  old demo tournaments to remove : {series.count()}')
        self.stdout.write(f'  old demo events to remove      : {old_events.count()}')
        self.stdout.write(f'  old demo users to remove       : {len(users)}')
        self.stdout.write('  other (legacy) tournaments of this event, removed only with --remove-legacy-tournaments: '
                          + (', '.join(self._legacy_series().values_list('name', flat=True)) or 'none'))
        self.stdout.write(f'  this championship already there: {mine.count()} tournament(s)')
        self.stdout.write(f'  would build: {len(self.taluks)} village tournaments x {TEAMS_PER_TALUK} teams, then taluk, '
                          'revenue-division and district levels.')

    def _delete_teams_and_series(self, series_qs, teams_qs):
        series_ids = list(series_qs.values_list('id', flat=True))
        team_ids = list(teams_qs.values_list('id', flat=True))
        Match.objects.filter(Q(series_id__in=series_ids) | Q(team_a_id__in=team_ids) | Q(team_b_id__in=team_ids)).delete()
        ChallengeRequest.objects.filter(Q(ladder_series_id__in=series_ids) | Q(challenger_team_id__in=team_ids)
                                        | Q(opponent_team_id__in=team_ids)).delete()
        TournamentQualification.objects.filter(Q(source_series_id__in=series_ids) | Q(target_series_id__in=series_ids)
                                               | Q(team_id__in=team_ids)).delete()
        TournamentTeamRegistration.objects.filter(Q(series_id__in=series_ids) | Q(team_id__in=team_ids)).delete()
        LadderEntry.objects.filter(Q(series_id__in=series_ids) | Q(team_id__in=team_ids)).delete()
        TournamentSeries.objects.filter(id__in=series_ids).update(next_series=None)
        Team.objects.filter(id__in=team_ids).delete()
        TournamentSeries.objects.filter(id__in=series_ids).delete()
        return len(series_ids), len(team_ids)

    def _delete_users(self, user_ids, chunk=300):
        """Delete users in batches (one collector pass per batch, not per user); a batch that hits a protected
        reference falls back to one-by-one so only the referenced users are kept."""
        user_ids = list(user_ids)
        removed = skipped = 0
        for i in range(0, len(user_ids), chunk):
            batch = user_ids[i:i + chunk]
            try:
                with transaction.atomic():
                    User.objects.filter(id__in=batch).delete()
                removed += len(batch)
            except ProtectedError:
                for uid in batch:
                    try:
                        with transaction.atomic():
                            User.objects.filter(id=uid).delete()
                        removed += 1
                    except ProtectedError:
                        skipped += 1
            self.stdout.write(f'    users: {min(i + chunk, len(user_ids))}/{len(user_ids)}')
        return removed, skipped

    def _remove_old_demo(self):
        series, users, old_events = self._old_demo_querysets()
        self.stdout.write('\nRemoving the old demo cricket data (geography, real users and other tournaments stay)...')
        with transaction.atomic():
            demo_leaders = list(users)
            teams = Team.objects.filter(event=self.event, team_leader_id__in=demo_leaders) if self.event else Team.objects.none()
            s, t = self._delete_teams_and_series(series, teams)
            e = old_events.count()
            old_events.delete()
            # Teams of the demo leaders in OTHER events (seed_demo_data) go with their events / users.
            for i in range(0, len(demo_leaders), 500):
                Team.objects.filter(team_leader_id__in=demo_leaders[i:i + 500]).delete()
            removed, skipped = self._delete_users(users)
            # placeholder villages from the old --all-places seeder (never real geography)
            test_villages = Village.objects.filter(name__contains='(test village')
            Area.objects.filter(village__in=test_villages, users__isnull=True).delete()
        self.stdout.write(f'  removed {s} tournament(s), {t} team(s), {e} demo event(s), {removed} demo user(s)'
                          + (f' ({skipped} user(s) kept: still referenced elsewhere)' if skipped else ''))

    def _legacy_series(self):
        return TournamentSeries.objects.filter(event=self.event).exclude(description=MARKER)

    def _remove_legacy_series(self):
        legacy = self._legacy_series()
        names = list(legacy.values_list('name', flat=True))
        with transaction.atomic():
            s, _ = self._delete_teams_and_series(legacy, Team.objects.none())
        self.stdout.write(f'\nRemoved {s} older tournament(s) with their matches and points: ' + ', '.join(names))

    def _remove_championship(self):
        self.stdout.write('\nRemoving the previous Villupuram championship before rebuilding...')
        with transaction.atomic():
            series = TournamentSeries.objects.filter(event=self.event, description=MARKER)
            teams = Team.objects.filter(event=self.event, team_leader__email__iendswith=SEED_DOMAIN)
            s, t = self._delete_teams_and_series(series, teams)
            users = list(User.objects.filter(email__iendswith=SEED_DOMAIN).values_list('id', flat=True))
            removed, _ = self._delete_users(users)
        self.stdout.write(f'  removed {s} tournament(s), {t} team(s), {removed} user(s)')

    # ------------------------------------------------------------------ users / teams
    def _user(self, village, full_name, email, rng):
        user = User.objects.filter(email=email).first()
        if user:
            return user
        district = village.taluk.revenue_division.district
        area = Area.objects.filter(district=district, village=village, name=village.name).first() \
            or Area.objects.create(district=district, village=village, name=village.name, pin_code=None)
        user = User.objects.create(email=email, full_name=full_name, mobile=next_mobile(), role=User.BENEFICIARY,
                                   area=area, password=self.pw_hash, is_active=True, gender='M',
                                   age=rng.randint(17, 34))
        self.made['users'] += 1
        return user

    def _person(self, rng, used):
        while True:
            name = f'{rng.choice(INITIAL)}. {rng.choice(FIRST)}'
            if name not in used:
                used.add(name)
                return name

    def _team(self, village, label):
        taluk = village.taluk
        name = f'{village.name} {label}'
        existing = Team.objects.filter(event=self.event, name=name).first()
        if existing is not None:
            if existing.team_leader.email.lower().endswith(SEED_DOMAIN):
                return existing
            name = f'{village.name} ({taluk.name}) {label}'
            existing = Team.objects.filter(event=self.event, name=name).first()
            if existing is not None:
                return existing
        rng = random.Random(f'squad-{taluk.name}-{village.name}')
        base = slug(name)
        used = set()
        captain_name = self._person(rng, used)
        leader = self._user(village, f'{captain_name} (Captain)', f'{base}.captain{SEED_DOMAIN}', rng)
        team = Team.objects.create(event=self.event, name=name, team_leader=leader, contact_number=leader.mobile,
                                   email=leader.email,
                                   description=f'{village.name} village cricket club, {taluk.name} Taluk, {self.district.name} District.')
        TeamMember.objects.create(team=team, user=leader, member_type=TeamMember.TYPE_PLAYER,
                                  status=TeamMember.STATUS_ACCEPTED, position=PLAYER_POSITIONS[0], player_number='1')
        plan = [(TeamMember.TYPE_PLAYER, PLAYER_POSITIONS[i], f'{i + 1}') for i in range(1, 11)]
        plan += [(TeamMember.TYPE_SUBSTITUTE, pos, f'{12 + i}') for i, pos in enumerate(SUB_POSITIONS)]
        plan += [(TeamMember.TYPE_UMPIRE, '', ''), (TeamMember.TYPE_MENTOR, '', '')]
        for n, (member_type, position, number) in enumerate(plan, start=1):
            person = self._person(rng, used)
            full = person if member_type in ('player', 'substitute') else f'{person} ({member_type.title()})'
            user = self._user(village, full, f'{base}.{member_type}{n}{SEED_DOMAIN}', rng)
            TeamMember.objects.create(team=team, user=user, member_type=member_type, status=TeamMember.STATUS_ACCEPTED,
                                      position=position, player_number=number)
        team.complete_registration()   # full 11 + 4 squad was just added -> registered
        self.made['teams'] += 1
        return team

    def _pick_villages(self, taluk):
        villages = list(Village.objects.filter(taluk=taluk, is_active=True).exclude(name__contains='(test village')
                        .order_by('name'))
        if len(villages) < TEAMS_PER_TALUK:
            raise CommandError(f'{taluk.name} has only {len(villages)} villages; need {TEAMS_PER_TALUK}.')
        step = len(villages) / TEAMS_PER_TALUK            # spread over the alphabet - not just "A..." villages
        return [villages[int(i * step + step / 2)] for i in range(TEAMS_PER_TALUK)]

    # ------------------------------------------------------------------ tournaments
    def _village_series(self, taluk):
        found = TournamentSeries.objects.filter(event=self.event, ladder_enabled=True, hierarchy_level='village',
                                                taluk=taluk, description=MARKER).first()
        if found:
            return found
        series = TournamentSeries.objects.create(
            event=self.event, name=f'{taluk.name} Taluk Village Level Cricket Tournament', description=MARKER,
            ladder_enabled=True, hierarchy_level='village', taluk=taluk, overs=OVERS,
            qualification_count=VILLAGE_QUALIFIERS)
        ladder.ensure_level_rules(series)
        return series

    def _register(self, series, taluk):
        if series.finalized_at:          # already played and closed by an earlier run - nothing to register
            return
        villages = self._pick_villages(taluk)
        rotation = list(SUFFIXES)
        random.Random(f'suffix-{taluk.name}').shuffle(rotation)
        for village, label in zip(villages, rotation):
            team = self._team(village, label)
            reg = TournamentTeamRegistration.objects.filter(series=series, team=team).first()
            if reg is None:
                reg = lt.register_team(series, team, team.team_leader)
            if reg.status == TournamentTeamRegistration.STATUS_PENDING:
                lt.review_registration(reg.id, self.actor, True)
        self._rejected_example(series, taluk, villages)

    def _rejected_example(self, series, taluk, picked):
        """One extra application per taluk that the admin rejected (shows the 'Rejected' state in the admin screen)."""
        spare = [v for v in Village.objects.filter(taluk=taluk, is_active=True).exclude(name__contains='(test village')
                 .order_by('name') if v.id not in {p.id for p in picked}]
        if not spare:
            return
        village = spare[len(spare) // 3]
        team = self._team(village, 'Youth Club')
        reg = TournamentTeamRegistration.objects.filter(series=series, team=team).first()
        if reg is None:
            reg = lt.register_team(series, team, team.team_leader)
        if reg.status == TournamentTeamRegistration.STATUS_PENDING:
            lt.review_registration(reg.id, self.actor, False)

    def _entries(self, series):
        return [e.team for e in sorted(ladder.active_entries(series), key=lambda e: e.id)]

    def _strength(self, series, team):
        return 0.55 + random.Random(f'str-{series.hierarchy_level}-{team.name}').random()

    def _roster(self, team):
        """The 11 playing members in batting order, and the five who bowl (the four bowlers + one all-rounder)."""
        cache = self.__dict__.setdefault('_rosters', {})
        if team.id not in cache:
            players = list(TeamMember.objects.filter(team=team, member_type=TeamMember.TYPE_PLAYER,
                                                     status=TeamMember.STATUS_ACCEPTED)
                           .select_related('user').order_by('id'))
            batters = [(m.id, m.user.full_name) for m in players]
            bowlers = [(m.id, m.user.full_name) for m in players if m.position == 'Bowler']
            bowlers += [(m.id, m.user.full_name) for m in players if m.position == 'All-Rounder'][:max(0, 5 - len(bowlers))]
            cache[team.id] = {'batters': batters, 'bowlers': bowlers}
        return cache[team.id]

    def _play(self, series, pairs, start, per_day=2):
        """Admin fixes each match, then it is scored ball by ball (real player figures) and completed."""
        level_label = ladder.level_label(series.hierarchy_level)
        for k, (a, b) in enumerate(pairs):
            if ladder.active_entries(series, team_id__in=[a.id, b.id]).count() != 2:
                continue  # already promoted while this round was being played
            rng = random.Random(f'm-{series.name}-{a.name}-{b.name}-{Match.objects.filter(series=series).count()}')
            sa, sb = self._strength(series, a), self._strength(series, b)
            a_wins = rng.random() < sa / (sa + sb)
            win = rng.randint(88, 142)
            lose = max(46, win - rng.randint(4, 38))
            first, second = (a, b) if rng.random() < 0.5 else (b, a)          # the toss
            winner = a if a_wins else b
            if winner is first:                                               # defended its total
                first_total, second_total = win, lose
            else:                                                             # chased it down
                first_total = rng.randint(70, 138)
                second_total = first_total + 1 + rng.randint(0, 3)
            date = start + datetime.timedelta(days=k // per_day)
            time = datetime.time(9, 0) if k % 2 == 0 else datetime.time(14, 0)
            village = ladder.team_village(a)
            match = lt.create_match(series, a, b, self.actor, date=date, time=time,
                                    venue=f'{village.name} Village Ground' if village else '')
            match.scorecard = seed_scorecards.build_scorecard(
                first=first.id, second=second.id, first_total=first_total, second_total=second_total,
                rosters={a.id: self._roster(a), b.id: self._roster(b)}, rng=rng, level_label=level_label, overs=OVERS)
            match.save(update_fields=['scorecard'])
            complete_match(match, 0, 0)
            self.made['matches'] += 1

    def _round_robin(self, series, start, per_day=2):
        series.refresh_from_db()
        if series.finalized_at:
            return
        if series.hierarchy_level == 'district':
            if not Match.objects.filter(series=series).exists():
                self._play(series, list(itertools.combinations(self._entries(series), 2)), start, per_day)
            return
        # Demonstration: allow admin-arranged repeat matches until fewer than two active teams remain.
        # Bound the loop, so a custom zero-points rule cannot cause an infinite seed run.
        for round_index in range(30):
            teams = self._entries(series)
            if len(teams) < 2:
                break
            self._play(series, list(itertools.combinations(teams, 2)),
                       start + datetime.timedelta(days=round_index * 7), per_day)

    def _mark(self, series, qualifiers):
        series.refresh_from_db()
        fields = []
        if series.description != MARKER:
            series.description = MARKER
            fields.append('description')
        if series.qualification_count != qualifiers:
            series.qualification_count = qualifiers
            fields.append('qualification_count')
        if series.overs != OVERS:
            series.overs = OVERS
            fields.append('overs')
        if fields:
            series.save(update_fields=fields)

    def _qualify(self, series, next_qualifiers):
        series.refresh_from_db()
        if series.finalized_at:
            target = series.next_series
            if target is not None:
                self._mark(target, next_qualifiers)      # e.g. finalized by hand in the admin screen
            return target
        result = lt.qualify(series, self.actor)
        target = TournamentSeries.objects.get(pk=result['next_series']) if result['next_series'] else None
        if target is not None:
            self._mark(target, next_qualifiers)
        return target

    def _build(self):
        stop = self.stop_at
        self.stdout.write('\nBuilding the championship (teams, squads, registrations, matches, qualification)...')
        village_series = []
        for taluk in self.taluks:
            series = self._village_series(taluk)
            with transaction.atomic():
                self._register(series, taluk)
            village_series.append(series)
        self.stdout.write(f'  village level: {len(village_series)} tournaments registered')

        # Village Level: round robin, top 4 -> Taluk Level
        for series in village_series:
            self._round_robin(series, VILLAGE_START, per_day=6)
        if self._stopped('village', 'village level played - NOT closed yet (eligible teams already promoted)'):
            return
        taluk_series = self._finalize_all(village_series, QUALIFIERS['taluk'])
        self.stdout.write('  village level: closed, teams reaching 10 points moved to the Taluk Level')

        # Taluk Level: round robin, top 4 -> Revenue Division Level
        for series in taluk_series:
            self._round_robin(series, TALUK_START, per_day=1)
        if self._stopped('taluk', 'taluk level played - NOT finalized yet'):
            return
        division_series = self._finalize_all(taluk_series, QUALIFIERS['revenue_division'])
        self.stdout.write('  taluk level: closed, teams reaching 20 points moved to the Revenue Division Level')

        # Revenue Division Level: round robin, top 4 -> District Level
        for series in division_series:
            self._round_robin(series, DIVISION_START, per_day=6)
        if self._stopped('revenue_division', 'revenue division level played - NOT finalized yet'):
            return
        district_series = self._finalize_all(division_series, QUALIFIERS['district'])
        self.stdout.write('  revenue division level: closed, teams reaching 30 points moved to the District Level')

        # District Level: round robin; the winner of the table is the District Champion (last level)
        for series in district_series:
            self._round_robin(series, DISTRICT_START, per_day=2)
        if self._stopped('district', 'district level played - NOT finalized yet'):
            return
        self._finalize_all(district_series, 1)
        self.final_series = district_series
        self.stdout.write('  district level: finalized, District Champion crowned')

    def _stopped(self, level, message):
        if self.stop_at != level:
            return False
        self.stdout.write(f'  {message}.')
        return True

    def _finalize_all(self, series_list, next_qualifiers):
        """Admin finalizes each tournament: eligible teams have already moved to the next-level tournament."""
        targets = {}
        for series in series_list:
            target = self._qualify(series, next_qualifiers)
            if target is not None:
                targets[target.id] = target
        return list(targets.values())

    # ------------------------------------------------------------------ report
    def _verify(self):
        from events.cricket_data_check import verify
        issues, stats = verify(self.event.id, MARKER)
        self.stdout.write('  Self-check  : ' + ', '.join(f'{v} {k}' for k, v in stats.items()))
        if issues:
            for i in issues[:30]:
                self.stdout.write(self.style.ERROR('  PROBLEM: ' + i))
            raise CommandError(f'{len(issues)} data problem(s) after seeding')
        self.stdout.write(self.style.SUCCESS('  Self-check passed: every team is linked to its tournaments, matches and qualification history.'))

    def _summary(self):
        self.stdout.write(self.style.SUCCESS('\nVillupuram District championship ready.'))
        self.stdout.write(f'  Admin login : {self.admin_user.email} / {PASSWORD}')
        self.stdout.write(f'  This run    : {self.made["teams"]} teams (incl. 1 rejected application per taluk), {self.made["users"]} users, {self.made["matches"]} matches created')
        qs = TournamentSeries.objects.filter(event=self.event, description=MARKER)
        rows = [('Village Level', qs.filter(hierarchy_level='village')),
                ('Taluk Level', qs.filter(hierarchy_level='taluk')),
                ('Revenue Division Level', qs.filter(hierarchy_level='revenue_division')),
                ('District Level', qs.filter(hierarchy_level='district'))]
        for label, lq in rows:
            self.stdout.write(f'  {label:<28}: {lq.count()} tournament(s), '
                              f'{lq.filter(finalized_at__isnull=False).count()} closed, '
                              f'{LadderEntry.objects.filter(series__in=lq).count()} team entries, '
                              f'{Match.objects.filter(series__in=lq, status=Match.STATUS_COMPLETED).count()} matches')
        self.stdout.write(f'  Qualification records: {TournamentQualification.objects.filter(source_series__in=qs).count()}')
        if self.stop_at:
            self.stdout.write(self.style.WARNING(f'  Stopped at the {self.stop_at} level: finalize it as admin, then run the command '
                                                 'again (or finalize the next levels in the admin screen).'))
        for series in self.final_series:
            top = ladder.rank_entries(ladder._entries(series))
            if top and series.finalized_at:
                self.stdout.write(self.style.SUCCESS(f'  DISTRICT CHAMPION: {top[0].team.name} ({ladder.team_village(top[0].team).taluk.name} Taluk)'
                                                     f'   captain login: {top[0].team.team_leader.email} / {PASSWORD}'))
