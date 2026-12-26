"""Level tournaments: an admin-created tournament for ONE place at ONE level.

    Village  - one village            (teams of that village)
    Taluk    - one taluk              (teams of that taluk)
    Revenue Division / District / Zone - the same, one place each
    Tamil Nadu State - the whole state

The flow, all on top of the points-ladder engine in ``ladder.py``:

1. admin creates the tournament and picks the AREA (``TournamentSeries.hierarchy_level`` + the area column).
   Four levels only; each is held over an area, never over one village:
       Village Level           -> a Taluk   (every village team of the taluk plays every other one)
       Taluk Level             -> a Taluk
       Revenue Division Level  -> a Revenue Division
       District Level          -> a District
2. a team leader registers the team -> ``TournamentTeamRegistration`` (pending); the team's village
   must lie inside the tournament's place;
3. admin approves -> the team gets a ``LadderEntry`` at the tournament's level (rejects -> nothing);
4. matches: teams challenge each other (``ladder.create_challenge``) or the admin fixes a match;
   results award ladder points and promote each eligible team immediately;
5. at 10/20/30 cumulative points each team is approved in its next area tournament and recorded once
   in ``TournamentQualification``. Admin may close the source; District retains champion finalization.

A series with an empty ``hierarchy_level`` is still the old one-ladder-for-everything tournament.
"""
from __future__ import annotations

import datetime

from django.db import transaction
from django.utils import timezone


from . import ladder
from .models import (
    STAGE_INITIAL, LadderEntry, Match, Team, TournamentQualification, TournamentSeries,
    TournamentTeamRegistration,
)

LevelError = ladder.LadderError

AREA_LEVELS = ladder.AREA_LEVELS          # village, taluk, revenue_division, district
PLACE_FIELD = ladder.AREA_FIELD           # level -> the geography column the tournament is held over


def is_level_series(series) -> bool:
    return bool(series.hierarchy_level)


def is_qualification_only(series) -> bool:
    """True for every level above the first: teams get in only by qualifying from the level below."""
    return bool(series.hierarchy_level) and series.hierarchy_level != AREA_LEVELS[0]


def district_of(series):
    """Resolve the district of both current taluk pools and older single-village pools."""
    level = series.hierarchy_level
    if level == 'district':
        return series.district
    if level == 'revenue_division' and series.revenue_division_id:
        return series.revenue_division.district
    if level == 'village' and series.village_id:
        return series.village.taluk.revenue_division.district
    if level in ('taluk', 'village') and series.taluk_id:
        return series.taluk.revenue_division.district
    return None


def place_of(series):
    """``(id, name)`` of the AREA the tournament is held over (a Village Level tournament: its taluk)."""
    return ladder.series_place(series)


def is_championship_final(series) -> bool:
    """The District Level is the last step: the winner of its points table is the District Champion."""
    return series.hierarchy_level == 'district'


def next_area_level(level):
    i = AREA_LEVELS.index(level) if level in AREA_LEVELS else -1
    return AREA_LEVELS[i + 1] if 0 <= i < len(AREA_LEVELS) - 1 else None


def covers(series, village, zmap=None) -> bool:
    """Is `village` inside the area of this tournament?  Any village of the area qualifies - not only one."""
    place = place_of(series)
    if place is None or village is None:
        return False
    if series.hierarchy_level == 'village' and series.village_id:
        return village.id == series.village_id
    taluk = village.taluk
    division = taluk.revenue_division
    field = PLACE_FIELD[series.hierarchy_level]
    return place[0] == {'taluk': taluk.id, 'revenue_division': division.id, 'district': division.district_id}[field]


def set_place(series_attrs: dict, level: str, village=None):
    """Fill the area columns of a series (dict of field values) for `level` from any village inside it."""
    for f in ('zone', 'district', 'revenue_division', 'taluk', 'village'):
        series_attrs[f] = None
    taluk = village.taluk
    division = taluk.revenue_division
    series_attrs[PLACE_FIELD[level]] = {'taluk': taluk, 'revenue_division': division,
                                        'district': division.district}[PLACE_FIELD[level]]


# ── registration ──────────────────────────────────────────────────────────

def _check_open(series):
    if not series.ladder_enabled or not is_level_series(series):
        raise LevelError('This is not a level tournament.')
    if series.finalized_at:
        raise LevelError('This tournament is closed — no more teams can register.', 'finalized')


@transaction.atomic
def register_team(series, team: Team, actor) -> TournamentTeamRegistration:
    ladder.lock_area_event(series)
    series.refresh_from_db()
    _check_open(series)
    if team.event_id != series.event_id:
        raise LevelError('This team belongs to a different game.')
    if team.team_leader_id != actor.id and not actor.is_admin:
        raise LevelError('Only the team leader can register this team.', 'forbidden')
    if not team.is_registered:
        raise LevelError(team.registration_block_reason(), 'registration_incomplete')
    if is_qualification_only(series) and not actor.is_admin:
        # Taluk / Revenue Division / District tournaments are entered by QUALIFYING from the level below
        # (finalized points table).  Only an admin may add a wildcard team by hand.
        raise LevelError(f'Teams enter the {ladder.level_label(series.hierarchy_level)} tournament by qualifying '
                         f'from the level below. Direct registration is closed.', 'qualification_only')
    village = ladder.team_village(team)
    if village is None:
        raise LevelError('Your team leader profile is not linked to a Tamil Nadu village yet. '
                         'Ask an admin to map your Area to its village, then register again.', 'no_village')
    if not covers(series, village):
        place = place_of(series)
        raise LevelError(f'This is the {ladder.level_label(series.hierarchy_level)} tournament of '
                         f'{place[1] if place else "another place"}. Your team ({village.name}) is outside it.', 'scope')
    if LadderEntry.objects.filter(series=series, team=team).exists():
        raise LevelError('This team is already in the tournament.', 'duplicate')
    reg, created = TournamentTeamRegistration.objects.get_or_create(series=series, team=team)
    if not created:
        if reg.status == TournamentTeamRegistration.STATUS_PENDING:
            raise LevelError('Your registration is already waiting for admin approval.', 'duplicate')
        if reg.status == TournamentTeamRegistration.STATUS_APPROVED:
            raise LevelError('This team is already approved.', 'duplicate')
        reg.status = TournamentTeamRegistration.STATUS_PENDING   # rejected before: apply again
        reg.reviewed_at = None
        reg.reviewed_by = None
        reg.save(update_fields=['status', 'reviewed_at', 'reviewed_by'])
    return reg


def _add_entry(series, team, source=None):
    village = ladder.team_village(team)
    if village is None:
        raise LevelError(f'"{team.name}" has no village linked, so it cannot be placed.', 'no_village')
    entry, made = LadderEntry.objects.get_or_create(
        series=series, team=team,
        defaults={'village': village, 'level': series.hierarchy_level,
                  'history': [{'event': 'joined', 'level': series.hierarchy_level,
                               'from': source, 'at': timezone.now().isoformat()}]})
    return entry


@transaction.atomic
def review_registration(reg_id: int, admin, approve: bool) -> TournamentTeamRegistration:
    reg_series = TournamentTeamRegistration.objects.get(pk=reg_id).series
    ladder.lock_area_event(reg_series)
    reg = TournamentTeamRegistration.objects.select_for_update(of=('self',)).select_related(
        'series', 'team__team_leader').get(pk=reg_id)
    series = reg.series
    if series.finalized_at:
        raise LevelError('This tournament is closed.', 'finalized')
    if reg.status != TournamentTeamRegistration.STATUS_PENDING:
        raise LevelError(f'This registration is already {reg.get_status_display().lower()}.', 'closed')
    if approve:
        if not reg.team.is_registered:
            raise LevelError('This team\'s registration is incomplete, so it cannot be approved yet.', 'registration_incomplete')
        village = ladder.team_village(reg.team)
        if village is None or not covers(series, village):
            raise LevelError('The team is no longer inside this tournament\'s place.', 'scope')
        _add_entry(series, reg.team)
        reg.status = TournamentTeamRegistration.STATUS_APPROVED
    else:
        reg.status = TournamentTeamRegistration.STATUS_REJECTED
    reg.reviewed_at, reg.reviewed_by = timezone.now(), admin
    reg.save(update_fields=['status', 'reviewed_at', 'reviewed_by'])
    ladder._notify(reg.team.team_leader, ladder.Notification.TYPE_EVENT_CHALLENGE_APPROVED,
                   'Registration ' + ('approved' if approve else 'rejected'),
                   f'"{reg.team.name}" was {"approved for" if approve else "rejected from"} "{series.name}".')
    return reg


# ── matches ───────────────────────────────────────────────────────────────

@transaction.atomic
def create_match(series, team_a: Team, team_b: Team, admin, *, date=None, time=None, venue='') -> Match:
    """Admin fixes a match between two approved teams of the same tournament."""
    ladder.lock_area_event(series)
    series = TournamentSeries.objects.select_for_update().get(pk=series.pk)
    _check_open(series)
    if team_a.id == team_b.id:
        raise LevelError('A team cannot play itself.', 'self')
    entries = {e.team_id: e for e in LadderEntry.objects.filter(series=series, team__in=[team_a, team_b])}
    for team in (team_a, team_b):
        if team.id not in entries:
            raise LevelError(f'"{team.name}" is not an approved team of this tournament.', 'not_joined')
    for team in (team_a, team_b):
        if ladder.is_promoted(entries[team.id]):
            raise LevelError(f'"{team.name}" has moved to the next level.', 'promoted')
        if ladder.has_unplayed_match(series, team.id):
            raise LevelError(f'"{team.name}" already has a match waiting to be played.', 'busy')
    event = series.event
    match = Match.objects.create(
        event=event, series=series, ladder_level=series.hierarchy_level, team_a=team_a, team_b=team_b,
        date=date or timezone.localdate(), time=time or event.event_time or datetime.time(9, 0),
        venue=venue or event.venue or 'To be decided')
    for team in (team_a, team_b):
        ladder._notify(team.team_leader, ladder.Notification.TYPE_EVENT_CHALLENGE_APPROVED, 'Match scheduled',
                       f'{team_a.name} vs {team_b.name} in "{series.name}" on {match.date}.')
    return match


# ── qualification ─────────────────────────────────────────────────────────

def next_series_for(series, village, *, create=True):
    """The tournament of the next level whose area contains `village` (created when missing).
    Village -> Taluk (same taluk) -> Revenue Division -> District."""
    if series.hierarchy_level == 'district':              # last level - nothing above it
        return None
    upcoming = next_area_level(series.hierarchy_level)
    if upcoming is None:
        return None
    # Serialize next-pool discovery across feeder tournaments of the same event.
    if create:
        from .models import Event
        Event.objects.select_for_update().get(pk=series.event_id)
    if series.next_series_id and series.next_series.hierarchy_level == upcoming and covers(series.next_series, village):
        return series.next_series
    attrs = {}
    set_place(attrs, upcoming, village)
    lookup = {'event': series.event, 'ladder_enabled': True, 'hierarchy_level': upcoming,
              **({'stage': STAGE_INITIAL} if upcoming == 'district' else {}),
              **{k: v for k, v in attrs.items() if v is not None}}
    candidates = TournamentSeries.objects.filter(**lookup).order_by('-id')
    found = candidates.filter(finalized_at__isnull=True).first() or candidates.first()
    if found or not create:
        return found
    place = getattr(attrs[PLACE_FIELD[upcoming]], 'name')
    new = TournamentSeries.objects.create(
        event=series.event, name=f'{place} {ladder.level_label(upcoming)} Tournament',
        ladder_enabled=True, hierarchy_level=upcoming, overs=series.overs, tournament_level=series.tournament_level,
        top_rank_cutoff=ladder.top_cutoff(series), ticket_limit=ladder.ticket_limit_for(series),
        upset_multiplier=series.upset_multiplier, rematch_cooldown_days=series.rematch_cooldown_days,
        challenge_expiry_hours=series.challenge_expiry_hours, points_for_win=series.points_for_win,
        points_for_tie=series.points_for_tie, points_for_no_result=series.points_for_no_result,
        points_for_loss=series.points_for_loss,
        qualification_count=1 if upcoming == 'district' else series.qualification_count,
        stage=STAGE_INITIAL if upcoming == 'district' else series.stage, **attrs)
    ladder.ensure_level_rules(new, ladder.targets_for(series))
    return new


@transaction.atomic
def promote_ready(series, source_match=None):
    """Move each eligible team independently. Source records remain as history."""
    ladder.lock_area_event(series)
    series = TournamentSeries.objects.select_for_update().get(pk=series.pk)
    threshold = ladder.AREA_PROMOTION_TARGETS.get(series.hierarchy_level)
    if threshold is None or series.finalized_at:
        return []
    ranked = ladder.rank_entries(ladder.active_entries(series))
    out = []
    for rank, entry in enumerate(ranked, start=1):
        if entry.points < threshold or ladder.has_unplayed_match(series, entry.team_id):
            continue
        # The source series lock makes this operation idempotent. Lock the entry
        # before changing its points/history (and before refunding tickets).
        entry = LadderEntry.objects.select_for_update().get(pk=entry.pk)
        if entry.qualified_at is not None:
            continue
        target = next_series_for(series, entry.village)
        if target is None or target.finalized_at:
            # Keep the earned points; the admin can retry after opening the target.
            continue
        moved_at = timezone.now()
        move, created = TournamentQualification.objects.get_or_create(
            source_series=series, target_series=target, team=entry.team,
            defaults={'source_rank': rank, 'source_match': source_match if source_match and
                      entry.team_id in (source_match.team_a_id, source_match.team_b_id) else None})
        if not created:
            continue
        TournamentTeamRegistration.objects.update_or_create(
            series=target, team=entry.team,
            defaults={'status': TournamentTeamRegistration.STATUS_APPROVED,
                      'reviewed_at': moved_at, 'reviewed_by': None})
        destination = _add_entry(target, entry.team, source=series.id)
        destination = LadderEntry.objects.select_for_update().get(pk=destination.pk)
        # Preserve any already-recorded local points for an admin wildcard entry.
        destination.points += entry.points
        destination.history = list(destination.history) + [
            {'event': 'points_carried', 'from': series.id, 'points': entry.points, 'at': moved_at.isoformat()}]
        destination.save(update_fields=['points', 'history'])
        entry.qualified_at = moved_at
        entry.history = list(entry.history) + [{'event': 'qualified', 'to': target.id,
                                                'rank': rank, 'points': entry.points, 'at': moved_at.isoformat()}]
        entry.save(update_fields=['qualified_at', 'history'])
        series.next_series = target
        series.save(update_fields=['next_series'])
        ladder._close_pending_for_team(series, entry.team_id, 'promoted',
                                       f'{entry.team.name} moved up to {ladder.level_label(target.hierarchy_level)}.')
        ladder._notify(entry.team.team_leader, ladder.Notification.TYPE_EVENT_CHALLENGE_APPROVED,
                       'Your team moved up!',
                       f'"{entry.team.name}" reached {entry.points} points and moved to "{target.name}".')
        out.append({'team': entry.team_id, 'team_name': entry.team.name, 'rank': rank,
                    'points': entry.points, 'target_series': target.id})
        # Rare large point awards may meet more than one cumulative threshold.
        if target.hierarchy_level in ladder.AREA_PROMOTION_TARGETS and destination.points >= ladder.AREA_PROMOTION_TARGETS[target.hierarchy_level]:
            promote_ready(target)
    return out


@transaction.atomic
def qualify(series, admin) -> dict:
    """Close a level tournament and send its best teams to the next level (District: crown the winners)."""
    ladder.lock_area_event(series)
    locked = TournamentSeries.objects.select_for_update().get(pk=series.pk)
    if not is_level_series(locked):
        raise LevelError('This is not a level tournament.')
    if locked.finalized_at:
        raise LevelError('This tournament is already closed.', 'finalized')
    if Match.objects.filter(series=locked, status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE]).exists():
        raise LevelError('Finish (or cancel) the matches that are still waiting to be played first.', 'open_matches')
    if locked.hierarchy_level in ladder.AREA_PROMOTION_TARGETS:
        promoted = promote_ready(locked)
        locked.refresh_from_db()
        if ladder.active_entries(locked).filter(points__gte=ladder.AREA_PROMOTION_TARGETS[locked.hierarchy_level]).exists():
            raise LevelError('An eligible team could not move to the next level. Check the destination tournament.', 'promotion_pending')
        for entry in ladder.active_entries(locked):
            ladder._close_pending_for_team(locked, entry.team_id, 'cancelled', 'Tournament closed.')
        # Closing is explicit; it never awards a place to a below-target team.
        locked.finalized_at, locked.finalized_by = timezone.now(), admin
        locked.save(update_fields=['finalized_at', 'finalized_by'])
        return {'closed': True, 'next_series': locked.next_series_id,
                'next_series_name': locked.next_series.name if locked.next_series_id else None,
                'qualified': promoted}
    ranked = ladder.rank_entries(ladder._entries(locked))
    if not ranked:
        raise LevelError('No approved team is in this tournament yet.', 'empty')
    final = is_championship_final(locked)                  # District Level: only the winner (champion)
    if final and lower_levels_open(locked).exists():
        raise LevelError('Close all feeder levels before crowning the District Champion.', 'lower_levels_open')
    chosen = ranked[:1] if final else ranked[:max(1, locked.qualification_count)]
    if not any(e.played for e in chosen):
        raise LevelError('No match has been played yet, so nobody can qualify.', 'no_results')
    target = None if final else next_series_for(locked, chosen[0].village)
    if target is not None and target.finalized_at:
        raise LevelError(f'"{target.name}" is already closed.', 'finalized')
    out = []
    for rank, entry in enumerate(chosen, start=1):
        if target is not None:
            TournamentQualification.objects.get_or_create(
                source_series=locked, target_series=target, team=entry.team, defaults={'source_rank': rank})
            TournamentTeamRegistration.objects.update_or_create(
                series=target, team=entry.team,
                defaults={'status': TournamentTeamRegistration.STATUS_APPROVED, 'reviewed_at': timezone.now(),
                          'reviewed_by': admin})
            _add_entry(target, entry.team, source=locked.id)
        entry.qualified_at = timezone.now()
        entry.history = list(entry.history) + [{'event': 'qualified' if target else 'winner',
                                                'to': target.id if target else None, 'rank': rank,
                                                'at': timezone.now().isoformat()}]
        entry.save(update_fields=['qualified_at', 'history'])
        msg = (f'"{entry.team.name}" finished #{rank} in "{locked.name}" and moves on to "{target.name}".' if target
               else f'"{entry.team.name}" finished #{rank} in "{locked.name}".')
        ladder._notify(entry.team.team_leader, ladder.Notification.TYPE_EVENT_CHALLENGE_APPROVED,
                       'Your team qualified!' if target else 'Tournament finished', msg)
        out.append({'team': entry.team_id, 'team_name': entry.team.name, 'rank': rank})
    if target is not None:
        locked.next_series = target
    locked.finalized_at, locked.finalized_by = timezone.now(), admin
    locked.save(update_fields=['next_series', 'finalized_at', 'finalized_by'])
    return {'closed': True, 'next_series': target.id if target else None,
            'next_series_name': target.name if target else None, 'qualified': out}


AUTO_QUALIFY = True        # the seed command switches it off only for its --stop-at inspection runs


def lower_levels_open(series):
    """Tournaments of every LOWER level inside this tournament's area that are still not closed - while any exists,
    teams are still to arrive, so this table can not be decided yet."""
    lv = series.hierarchy_level
    base = TournamentSeries.objects.filter(event_id=series.event_id, ladder_enabled=True, finalized_at__isnull=True)
    if lv == 'taluk':
        return base.filter(hierarchy_level='village', taluk_id=series.taluk_id)
    if lv == 'revenue_division':
        return base.filter(hierarchy_level__in=('village', 'taluk'), taluk__revenue_division_id=series.revenue_division_id)
    if lv == 'district':
        return (base.filter(hierarchy_level__in=('village', 'taluk'), taluk__revenue_division__district_id=series.district_id)
                | base.filter(hierarchy_level='revenue_division', revenue_division__district_id=series.district_id))
    return base.none()


def round_robin_complete(series) -> bool:
    """Every team of the tournament has played every other team (and nothing is still waiting to be played)."""
    team_ids = list(LadderEntry.objects.filter(series=series).values_list('team_id', flat=True))
    if len(team_ids) < 2:
        return False
    if Match.objects.filter(series=series, status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE]).exists():
        return False
    done = set()
    for a, b in Match.objects.filter(series=series, status=Match.STATUS_COMPLETED).values_list('team_a_id', 'team_b_id'):
        done.add(frozenset((a, b)))
    need = len(team_ids) * (len(team_ids) - 1) // 2
    return sum(1 for pair in done if pair <= set(team_ids) and len(pair) == 2) >= need


def maybe_auto_qualify(series):
    """Automatically crown the District champion after its round robin and feeder closure.
    The first three levels promote each team on points, not by round robin completion."""
    if not AUTO_QUALIFY:
        return None
    try:
        series = TournamentSeries.objects.get(pk=series.pk)
        if series.hierarchy_level in ladder.AREA_PROMOTION_TARGETS:
            return None  # individual points-based promotion is handled when results are recorded
        if not is_level_series(series) or series.finalized_at or not round_robin_complete(series):
            return None
        if lower_levels_open(series).exists():
            return None                      # teams of the lower level are still to arrive
        from django.contrib.auth import get_user_model
        actor = (series.event.created_by if series.event.created_by_id else None) or \
            get_user_model().objects.filter(is_active=True, is_superuser=True).first() or \
            get_user_model().objects.filter(is_active=True).order_by('id').first()
        return qualify(series, actor)
    except LevelError:
        return None
    except Exception:                        # never let qualification break recording a match result
        import logging
        logging.getLogger(__name__).exception('automatic qualification failed for series %s', getattr(series, 'pk', None))
        return None


def registrations_payload(series, status=None, team_ids=None):
    qs = series.team_registrations.select_related('team__team_leader', 'reviewed_by').order_by('-submitted_at')
    if status:
        qs = qs.filter(status=status)
    if team_ids is not None:
        qs = qs.filter(team_id__in=team_ids)
    rows = []
    for r in qs:
        village = ladder.team_village(r.team)
        rows.append({'id': r.id, 'series': series.id, 'team': r.team_id, 'team_name': r.team.name,
                     'leader': r.team.team_leader.full_name, 'village': village.name if village else None,
                     'taluk': village.taluk.name if village else None,
                     'location': ladder.team_location(r.team, village, series.hierarchy_level), 'status': r.status,
                     'team_registration_status': r.team.registration_status,
                     'status_display': r.get_status_display(), 'submitted_at': r.submitted_at.isoformat(),
                     'reviewed_at': r.reviewed_at.isoformat() if r.reviewed_at else None})
    return rows
