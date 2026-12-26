"""Cricket points ladder — the whole progression and challenge rule-set.

    Village -> Taluk -> Revenue Division -> District -> Zone (N/S/E/W) -> State

How it works
------------
* The admin creates ONE cricket tournament (a ``TournamentSeries`` with
  ``ladder_enabled``) and sets the points needed to leave every level
  (``CricketLevelRule``).  There are no fixtures / match slots / Initial Match,
  Semi Final or Final stages in this flow.
* A team joins and is placed on the Village level, in the pool of its team
  leader's village.  Teams only ever play teams of the SAME level and the SAME
  pool (same village at Village level, same taluk at Taluk level, ... the whole
  state at State level).
* Inside a pool the teams are ranked by points.  The top ``top_rank_cutoff``
  (4) are "the top four".
    - top four  vs top four  -> no ticket
    - outside   vs top four  -> one ticket (unlimited while testing)
    - the challenged team accepts or rejects (a rejection ends the challenge)
    - a non-top-four team beating a top-four team gets DOUBLE points,
      a top-four win is worth the normal points
* A team's points are a running total that is carried to the next level.  As
  soon as the total reaches the level's target the team moves up (and leaves
  the lower pool).  At State level the top four by points are Tamil Nadu's top
  four.
* The same two teams can only meet once per ``rematch_cooldown_days`` (30),
  whichever of them sends the challenge.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Optional

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from geo.models import CricketZone
from notifications.models import Notification
from notifications.utils import safe_notify

from . import cricket
from .models import (
    CRICKET_LEVEL_CHOICES,
    CRICKET_LEVEL_STATE,
    CRICKET_LEVEL_VILLAGE,
    CRICKET_LEVEL_ZONE,
    ChallengeRequest,
    CricketLevelRule,
    LadderEntry,
    Match,
    Team,
    TeamMember,
    TournamentSeries,
)

LEVELS = [key for key, _ in CRICKET_LEVEL_CHOICES]
AREA_LEVELS_ORDER = ['village', 'taluk', 'revenue_division', 'district']
LEVEL_LABELS = dict(CRICKET_LEVEL_CHOICES)

# Cumulative points a team must hold to leave each level.  Editable per
# tournament by the admin; these are only the defaults.
DEFAULT_TARGETS = {
    'village': 10,
    'taluk': 20,
    'revenue_division': 30,
    'district': 40,
    'zone': 50,
    'state': 60,
}


AREA_PROMOTION_TARGETS = {'village': 10, 'taluk': 20, 'revenue_division': 30}
AREA_TICKET_DEFAULT = 3


def is_area(series):
    return series.hierarchy_level in AREA_LEVELS_ORDER


def lock_area_event(series):
    if is_area(series):
        from .models import Event
        Event.objects.select_for_update().get(pk=series.event_id)


def top_cutoff(series):
    return 4 if is_area(series) else series.top_rank_cutoff


def ticket_limit_for(series):
    return AREA_TICKET_DEFAULT if is_area(series) and series.ticket_limit is None else series.ticket_limit


def is_promoted(entry):
    return is_area(entry.series) and entry.level != 'district' and entry.qualified_at is not None


def active_entries(series, **filters):
    qs = _entries(series, **filters)
    return qs.filter(qualified_at__isnull=True) if is_area(series) and series.hierarchy_level != 'district' else qs


class LadderError(Exception):
    """A rule of the ladder was broken.  ``str(error)`` is shown to the user."""

    def __init__(self, message, code='invalid'):
        super().__init__(message)
        self.message = message
        self.code = code


# ──────────────────────────────────────────────────────────────────────────
# Small helpers
# ──────────────────────────────────────────────────────────────────────────

def is_cricket_event(event) -> bool:
    return (getattr(event, 'event_type', '') or '').strip().lower() == 'cricket'


def level_label(level: str) -> str:
    return LEVEL_LABELS.get(level, level)


def next_level(level: str) -> Optional[str]:
    i = LEVELS.index(level)
    return LEVELS[i + 1] if i + 1 < len(LEVELS) else None


def _notify(recipient, n_type, title, message, challenge=None):
    if recipient is None:
        return
    safe_notify(recipient=recipient, notification_type=n_type, title=title,
                message=message, challenge_request=challenge)


# ──────────────────────────────────────────────────────────────────────────
# Level targets
# ──────────────────────────────────────────────────────────────────────────

def validate_targets(mapping: dict) -> dict:
    """Targets must be positive whole numbers that strictly increase from
    Village up to State (points are carried over, so a lower target at a
    higher level would let a team skip levels)."""
    clean = {}
    previous = 0
    for level in LEVELS:
        if level not in mapping:
            raise LadderError(f'Target points are missing for {level_label(level)}.')
        try:
            value = int(mapping[level])
        except (TypeError, ValueError):
            raise LadderError(f'Target points for {level_label(level)} must be a whole number.')
        if value < 1:
            raise LadderError(f'Target points for {level_label(level)} must be at least 1.')
        if value <= previous:
            raise LadderError(
                f'Target points must increase at every level — {level_label(level)} ({value}) '
                f'must be higher than the level below it ({previous}).')
        clean[level] = value
        previous = value
    return clean


def ensure_level_rules(series: TournamentSeries, targets: Optional[dict] = None) -> dict:
    """Create / update the six level rules and return ``{level: target}``."""
    current = {r.level: r for r in series.level_rules.all()}
    merged = {lvl: (current[lvl].target_points if lvl in current else DEFAULT_TARGETS[lvl]) for lvl in LEVELS}
    if targets:
        merged.update({k: v for k, v in targets.items() if k in LEVELS})
    if is_area(series):
        merged = dict(DEFAULT_TARGETS)
    merged = validate_targets(merged)
    for level, value in merged.items():
        rule = current.get(level)
        if rule is None:
            CricketLevelRule.objects.create(series=series, level=level, target_points=value)
        elif rule.target_points != value:
            rule.target_points = value
            rule.save(update_fields=['target_points'])
    return merged


def targets_for(series: TournamentSeries) -> dict:
    rules = {r.level: r.target_points for r in series.level_rules.all()}
    return dict(DEFAULT_TARGETS) if is_area(series) else {lvl: rules.get(lvl, DEFAULT_TARGETS[lvl]) for lvl in LEVELS}


# ──────────────────────────────────────────────────────────────────────────
# Locations  (Village -> Taluk -> Revenue Division -> District -> Zone -> State)
# ──────────────────────────────────────────────────────────────────────────

def zone_map() -> dict:
    """``{district_id: (zone_id, zone_name)}`` from the admin-managed zones."""
    mapping = {}
    for zone in CricketZone.objects.filter(is_active=True).order_by('id').prefetch_related('districts'):
        for district in zone.districts.all():
            mapping.setdefault(district.id, (zone.id, zone.name))
    return mapping


def team_village(team):
    """The official village of a team = its team leader's profile Area -> Village."""
    area = getattr(team.team_leader, 'area', None)
    return getattr(area, 'village', None) if area else None


def location_of(village, level: str, zmap: Optional[dict] = None):
    """``(id, name)`` of the unit `village` belongs to at `level`, or None."""
    taluk = village.taluk
    division = taluk.revenue_division
    district = division.district
    if level == 'village':
        return village.id, village.name
    if level == 'taluk':
        return taluk.id, taluk.name
    if level == 'revenue_division':
        return division.id, division.name
    if level == 'district':
        return district.id, district.name
    if level == 'zone':
        zmap = zmap if zmap is not None else zone_map()
        return zmap.get(district.id)
    if level == 'state':
        return 0, 'Tamil Nadu'
    return None


# The four levels of an area tournament (Village, Taluk, Revenue Division, District) and the kind of
# area each one is played over.  A Village Level tournament is held for a whole TALUK: every village team
# of that taluk may register and play every other one.
AREA_LEVELS = ['village', 'taluk', 'revenue_division', 'district']
AREA_FIELD = {'village': 'taluk', 'taluk': 'taluk', 'revenue_division': 'revenue_division', 'district': 'district'}


def series_place(series):
    """``(id, name)`` of the area an area tournament is played over, or None."""
    level = series.hierarchy_level
    if not level:
        return None
    if level == 'village' and series.village_id:          # older, single-village tournaments
        return series.village_id, series.village.name
    field = AREA_FIELD.get(level)
    obj = getattr(series, field) if field else None
    return (obj.id, obj.name) if obj else None


def loc_in(series, village, level: str, zmap: Optional[dict] = None):
    """Like ``location_of`` but inside an area tournament every registered team is in ONE pool."""
    if series.hierarchy_level:
        place = series_place(series)
        return (series.id, place[1] if place else series.name)
    return location_of(village, level, zmap)


def _entries(series, **filters):
    return (LadderEntry.objects.filter(series=series, **filters)
            .select_related('team', 'team__team_leader',
                            'village__taluk__revenue_division__district__state'))


# ──────────────────────────────────────────────────────────────────────────
# Ranking
# ──────────────────────────────────────────────────────────────────────────

def _sort_key(entry: LadderEntry):
    return (-entry.points, -entry.won, -entry.nrr, entry.joined_at, entry.id)


def rank_entries(entries) -> list:
    return sorted(entries, key=_sort_key)


def pool_entries(series, level: str, location_id, zmap: Optional[dict] = None) -> list:
    """Ranked entries of one pool (one location at one level)."""
    zmap = zmap if zmap is not None else zone_map()
    result = []
    for entry in active_entries(series, level=level):
        loc = loc_in(series, entry.village, level, zmap)
        if loc is not None and loc[0] == location_id:
            result.append(entry)
    return rank_entries(result)


def pool_of(entry: LadderEntry, zmap: Optional[dict] = None) -> list:
    zmap = zmap if zmap is not None else zone_map()
    loc = loc_in(entry.series, entry.village, entry.level, zmap)
    if loc is None:
        return [entry]
    return pool_entries(entry.series, entry.level, loc[0], zmap)


def rank_in_pool(entry: LadderEntry, pool: Optional[list] = None, zmap=None) -> tuple:
    pool = pool if pool is not None else pool_of(entry, zmap)
    for index, candidate in enumerate(pool, start=1):
        if candidate.id == entry.id:
            return index, len(pool)
    return len(pool) + 1, len(pool)


def is_top_four(series: TournamentSeries, rank: Optional[int]) -> bool:
    if rank is None:
        return False
    if series.hierarchy_level and not is_area(series) and series.hierarchy_level != 'state':
        return 1 <= rank <= (series.qualification_count or series.top_rank_cutoff)
    return 1 <= rank <= top_cutoff(series)


# ──────────────────────────────────────────────────────────────────────────
# Tickets
# ──────────────────────────────────────────────────────────────────────────

def ticket_info(series: TournamentSeries, entry: LadderEntry) -> dict:
    limit = ticket_limit_for(series)
    unlimited = limit is None
    remaining = None if unlimited else max(limit - entry.tickets_used, 0)
    return {'unlimited': unlimited, 'limit': limit,
            'used': entry.tickets_used, 'remaining': remaining}


def _refund_ticket(challenge: ChallengeRequest):
    if challenge.ticket_consumed:
        LadderEntry.objects.filter(series_id=challenge.ladder_series_id, team_id=challenge.challenger_team_id,
                                   tickets_used__gt=0).update(tickets_used=F('tickets_used') - 1)
        challenge.ticket_consumed = False


# ──────────────────────────────────────────────────────────────────────────
# Joining the ladder
# ──────────────────────────────────────────────────────────────────────────

@transaction.atomic
def join_ladder(series: TournamentSeries, team: Team, actor) -> LadderEntry:
    if not series.ladder_enabled:
        raise LadderError('This tournament is not a cricket ladder tournament.')
    if series.finalized_at:
        raise LadderError('This tournament is finalized — no more teams can join.')
    if team.event_id != series.event_id:
        raise LadderError('This team belongs to a different game.')
    if team.team_leader_id != actor.id and not actor.is_admin:
        raise LadderError('Only the team leader can register this team.', 'forbidden')
    if not team.is_registered:
        raise LadderError(team.registration_block_reason(), 'registration_incomplete')
    existing = LadderEntry.objects.filter(series=series, team=team).first()
    if existing:
        raise LadderError('This team is already in the tournament.', 'duplicate')
    village = team_village(team)
    if village is None:
        raise LadderError(
            'Your team leader profile is not linked to a Tamil Nadu village yet. '
            'Ask an admin to map your Area to its village, then register again.', 'no_village')
    if village.taluk.revenue_division.district.state.name.strip().lower() != 'tamil nadu':
        raise LadderError('Only Tamil Nadu teams can join this tournament.')
    entry = LadderEntry.objects.create(
        series=series, team=team, village=village, level=CRICKET_LEVEL_VILLAGE,
        history=[{'event': 'joined', 'level': CRICKET_LEVEL_VILLAGE, 'at': timezone.now().isoformat()}],
    )
    return entry


# ──────────────────────────────────────────────────────────────────────────
# Challenge rules
# ──────────────────────────────────────────────────────────────────────────

def last_meeting(series: TournamentSeries, team_a_id: int, team_b_id: int):
    """The most recent ladder match between the two teams inside the cool-down."""
    since = timezone.now() - datetime.timedelta(days=series.rematch_cooldown_days)
    return (Match.objects.filter(event_id=series.event_id, created_at__gte=since)
            .exclude(ladder_level='').exclude(status=Match.STATUS_CANCELLED)
            .filter(Q(team_a_id=team_a_id, team_b_id=team_b_id) | Q(team_a_id=team_b_id, team_b_id=team_a_id))
            .order_by('-created_at').first())


def rematch_available_on(series, team_a_id, team_b_id):
    match = last_meeting(series, team_a_id, team_b_id)
    if match is None:
        return None
    return match.created_at + datetime.timedelta(days=series.rematch_cooldown_days)


def has_unplayed_match(series, team_id) -> bool:
    return (Match.objects.filter(series=series, status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE])
            .exclude(ladder_level='').filter(Q(team_a_id=team_id) | Q(team_b_id=team_id)).exists())


@dataclass
class ChallengeCheck:
    ok: bool
    reason: str = ''
    code: str = ''
    ticket_required: bool = False
    level: str = ''
    challenger_rank: Optional[int] = None
    opponent_rank: Optional[int] = None
    available_on: Optional[datetime.datetime] = None
    extra: dict = field(default_factory=dict)


def evaluate_challenge(series, challenger_team, opponent_team, *, zmap=None, pool=None,
                       challenger_entry=None, opponent_entry=None,
                       check_squad=True, check_busy=True, check_ticket=True) -> ChallengeCheck:
    """Every rule that decides whether `challenger_team` may challenge
    `opponent_team` right now.  Pure read — nothing is created or changed."""

    def fail(reason, code, **kw):
        return ChallengeCheck(False, reason, code, **kw)

    if not series.ladder_enabled:
        return fail('This tournament is not a cricket ladder tournament.', 'not_ladder')
    if series.finalized_at:
        return fail('This tournament is finalized — no more challenges can be played.', 'finalized')
    if challenger_team.id == opponent_team.id:
        return fail('A team cannot challenge itself.', 'self')
    if challenger_team.event_id != series.event_id or opponent_team.event_id != series.event_id:
        return fail('Both teams must belong to this tournament\'s game.', 'event')

    me = challenger_entry or LadderEntry.objects.filter(series=series, team=challenger_team).select_related(
        'village__taluk__revenue_division__district__state').first()
    them = opponent_entry or LadderEntry.objects.filter(series=series, team=opponent_team).select_related(
        'village__taluk__revenue_division__district__state').first()
    if me is None:
        return fail(f'"{challenger_team.name}" has not joined this tournament yet.', 'not_joined')
    if them is None:
        return fail(f'"{opponent_team.name}" has not joined this tournament yet.', 'opponent_not_joined')
    if is_promoted(me) or is_promoted(them):
        return fail('A promoted team must play in its new tournament.', 'promoted')
    if me.level != them.level:
        return fail(f'"{opponent_team.name}" is at {level_label(them.level)}, your team is at '
                    f'{level_label(me.level)}. Teams only play on the same level.', 'level')

    zmap = zmap if zmap is not None else zone_map()
    mine = loc_in(series, me.village, me.level, zmap)
    theirs = loc_in(series, them.village, them.level, zmap)
    if mine is None or theirs is None or mine[0] != theirs[0]:
        return fail(f'"{opponent_team.name}" is in a different {level_label(me.level).replace(" Level", "").lower()} '
                    f'pool ({theirs[1] if theirs else "unassigned"}). Teams only play inside their own pool.', 'pool')

    pool = pool if pool is not None else pool_entries(series, me.level, mine[0], zmap)
    my_rank, _ = rank_in_pool(me, pool)
    their_rank, _ = rank_in_pool(them, pool)
    base = dict(level=me.level, challenger_rank=my_rank, opponent_rank=their_rank)

    available_on = rematch_available_on(series, challenger_team.id, opponent_team.id)
    if available_on is not None:
        return fail(f'These two teams have already played within the last {series.rematch_cooldown_days} days. '
                    f'They can meet again on {timezone.localtime(available_on).strftime("%d %b %Y")}.',
                    'rematch', available_on=available_on, **base)

    if check_squad:
        if not challenger_team.is_registered:
            return fail('Your team registration is incomplete. Continue registration (add all 15 members and submit) '
                        'before you can challenge another team.', 'squad', **base)
        if not opponent_team.is_registered:
            return fail(f'"{opponent_team.name}" has not completed its registration and cannot be challenged.',
                        'opponent_squad', **base)
        if not challenger_team.can_challenge:
            return fail('Your squad must be complete (11 Players + 4 Substitutes + 1 Umpire + 1 Score Card Mentor, '
                        'all accepted) before you can challenge another team.', 'squad', **base)
        if not opponent_team.can_challenge:
            return fail(f'"{opponent_team.name}" does not have a complete squad yet and cannot be challenged.',
                        'opponent_squad', **base)

    if check_busy:
        if has_unplayed_match(series, challenger_team.id):
            return fail('Your team already has a match waiting to be played. Finish it before challenging again.',
                        'busy', **base)
        if has_unplayed_match(series, opponent_team.id):
            return fail(f'"{opponent_team.name}" already has a match waiting to be played.', 'opponent_busy', **base)
        if ChallengeRequest.objects.filter(ladder_series=series, status=ChallengeRequest.STATUS_PENDING,
                                           challenger_team=challenger_team).exists():
            return fail('You already have a challenge waiting for an answer. Withdraw it or wait for the reply.',
                        'pending_out', **base)
        if ChallengeRequest.objects.filter(
                ladder_series=series, status=ChallengeRequest.STATUS_PENDING).filter(
                Q(challenger_team=opponent_team, opponent_team=challenger_team)).exists():
            return fail(f'"{opponent_team.name}" has already challenged you — answer their challenge instead.',
                        'pending_in', **base)

    # Ticket: only a team from OUTSIDE the top four challenging a top-four team.
    ticket_required = (not is_top_four(series, my_rank)) and is_top_four(series, their_rank)
    if ticket_required:
        info = ticket_info(series, me)
        if check_ticket and not info['unlimited'] and info['remaining'] <= 0:
            return fail(f'You are outside the top {top_cutoff(series)} and have no tickets left to challenge '
                        f'a top-{top_cutoff(series)} team.', 'no_ticket', ticket_required=True, **base)
    return ChallengeCheck(True, ticket_required=ticket_required, **base)


@transaction.atomic
def create_challenge(series, challenger_team, opponent_team, user, *, message='', venue='',
                     proposed_date=None, proposed_time=None) -> ChallengeRequest:
    if challenger_team.team_leader_id != user.id and not user.is_admin:
        raise LadderError('Only the team leader can send a challenge on behalf of the team.', 'forbidden')
    lock_area_event(series)
    series.refresh_from_db()
    expire_stale(series)
    # Lock both rows so two simultaneous challenges cannot both spend the last ticket.
    list(LadderEntry.objects.select_for_update().filter(series=series, team__in=[challenger_team, opponent_team]))
    check = evaluate_challenge(series, challenger_team, opponent_team)
    if not check.ok:
        raise LadderError(check.reason, check.code)

    ticket_used = False
    if check.ticket_required:
        LadderEntry.objects.filter(series=series, team=challenger_team).update(tickets_used=F('tickets_used') + 1)
        ticket_used = True

    umpire = challenger_team.accepted_umpire
    mentor = challenger_team.accepted_mentor
    expires_at = None
    if series.challenge_expiry_hours:
        expires_at = timezone.now() + datetime.timedelta(hours=series.challenge_expiry_hours)
    challenge = ChallengeRequest.objects.create(
        challenger_team=challenger_team, opponent_team=opponent_team, event=series.event,
        team_leader=user, message=message or '',
        challenger_umpire=umpire.user if umpire else None,
        challenger_mentor=mentor.user if mentor else None,
        ladder_series=series, ladder_level=check.level,
        challenger_rank=check.challenger_rank, opponent_rank=check.opponent_rank,
        ticket_required=check.ticket_required, ticket_consumed=ticket_used,
        expires_at=expires_at, venue=venue or '', proposed_date=proposed_date, proposed_time=proposed_time,
    )
    ticket_note = ' A ticket was used because your team is outside the top four.' if ticket_used else ''
    _notify(opponent_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REQUEST, 'New Team Challenge',
            f'{challenger_team.name} (rank {check.challenger_rank}) has challenged your team '
            f'(rank {check.opponent_rank}) at {level_label(check.level)}. Accept or reject it in the tournament.',
            challenge)
    return challenge


@transaction.atomic
def expire_stale(series: TournamentSeries) -> int:
    """Close pending challenges nobody answered in time (ticket refunded)."""
    lock_area_event(series)
    now = timezone.now()
    stale = list(ChallengeRequest.objects.select_for_update(of=('self',)).filter(
        ladder_series=series, status=ChallengeRequest.STATUS_PENDING, expires_at__isnull=False, expires_at__lt=now,
    ).select_related('challenger_team__team_leader', 'opponent_team'))
    for challenge in stale:
        _close(challenge, 'expired', note='No reply before the challenge expired.')
        _notify(challenge.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED,
                'Challenge expired',
                f'"{challenge.opponent_team.name}" did not answer your challenge in time. '
                f'{"Your ticket was returned." if challenge.ticket_required else ""}'.strip(), challenge)
    return len(stale)


def _close(challenge: ChallengeRequest, reason: str, *, note='', decided_by=None):
    """Terminal state for a ladder challenge that did not become a match."""
    _refund_ticket(challenge)
    challenge.status = ChallengeRequest.STATUS_REJECTED
    if reason == 'declined':
        challenge.opponent_status = ChallengeRequest.OPPONENT_DECLINED
        challenge.opponent_responded_at = timezone.now()
    challenge.closed_reason = reason
    if note:
        challenge.admin_note = note
    challenge.decided_by = decided_by
    challenge.decided_at = timezone.now()
    challenge.save(update_fields=[
        'status', 'opponent_status', 'opponent_responded_at', 'closed_reason', 'admin_note',
        'decided_by', 'decided_at', 'ticket_consumed'])


def _locked_open_challenge(pk) -> ChallengeRequest:
    series_id = ChallengeRequest.objects.filter(pk=pk).values_list('ladder_series_id', flat=True).first()
    series = TournamentSeries.objects.filter(pk=series_id).first() if series_id else None
    if series is not None:
        lock_area_event(series)
    return ChallengeRequest.objects.select_for_update().get(pk=pk)


def accept_challenge(challenge_id: int, user) -> Match:
    """Accept; if the challenge turns out to be dead, close it for good (outside the rolled-back transaction)."""
    try:
        return _accept_challenge(challenge_id, user)
    except LadderError as exc:
        pending_close = getattr(exc, 'close_with', None)
        if pending_close:
            with transaction.atomic():
                challenge = _locked_open_challenge(challenge_id)
                if challenge.status == ChallengeRequest.STATUS_PENDING:
                    _close(challenge, pending_close[0], note=pending_close[1])
        raise


def _dead(message, code, reason, note):
    exc = LadderError(message, code)
    exc.close_with = (reason, note)
    return exc


@transaction.atomic
def _accept_challenge(challenge_id: int, user) -> Match:
    challenge = _locked_open_challenge(challenge_id)
    series = challenge.ladder_series
    if series is None:
        raise LadderError('This is not a ladder challenge.')
    opponent = challenge.opponent_team
    if opponent.team_leader_id != user.id and not user.is_admin:
        raise LadderError('Only the challenged team\'s leader can respond to this challenge.', 'forbidden')
    if challenge.status != ChallengeRequest.STATUS_PENDING:
        raise LadderError('This challenge has already been answered.', 'closed')
    if challenge.expires_at and challenge.expires_at < timezone.now():
        raise _dead('This challenge has expired.', 'expired', 'expired', 'No reply before the challenge expired.')

    list(LadderEntry.objects.select_for_update().filter(series=series, team__in=[challenge.challenger_team, opponent]))
    # Re-run the rules: things may have changed since the challenge was sent
    # (a promotion, another match fixed, the tournament finalized...).
    check = evaluate_challenge(series, challenge.challenger_team, opponent, check_busy=False, check_ticket=False)
    if not check.ok:
        raise _dead(f'This challenge is no longer valid: {check.reason}', check.code, 'cancelled', check.reason)
    if check.level != challenge.ladder_level:
        raise _dead('This challenge is no longer valid: the teams are no longer on the same level.', 'level',
                    'cancelled', 'The teams are no longer on the same level.')
    if has_unplayed_match(series, challenge.challenger_team_id):
        raise LadderError(f'"{challenge.challenger_team.name}" already has a match waiting to be played.', 'busy')
    if has_unplayed_match(series, opponent.id):
        raise LadderError('Your team already has a match waiting to be played. Finish it before accepting another.', 'busy')

    # Recheck ticket eligibility when ranks have changed while awaiting acceptance.
    if is_area(series) and check.ticket_required and not challenge.ticket_consumed:
        entry = LadderEntry.objects.get(series=series, team_id=challenge.challenger_team_id)
        if ticket_info(series, entry)['remaining'] == 0:
            raise _dead('The challenger now needs a ticket and has none left.', 'no_ticket', 'cancelled',
                        'Ranking changed and no direct battle ticket is available.')
        LadderEntry.objects.filter(pk=entry.pk).update(tickets_used=F('tickets_used') + 1)
        challenge.ticket_consumed = True
    elif is_area(series) and not check.ticket_required and challenge.ticket_consumed:
        _refund_ticket(challenge)
    if is_area(series):
        challenge.ticket_required = check.ticket_required
        challenge.save(update_fields=['ticket_required', 'ticket_consumed'])

    event = challenge.event
    match = Match.objects.create(
        event=event, challenge=challenge, series=series, ladder_level=check.level,
        team_a=challenge.challenger_team, team_b=opponent,
        date=challenge.proposed_date or timezone.localdate(),
        time=challenge.proposed_time or event.event_time or datetime.time(9, 0),
        venue=challenge.venue or event.venue or 'To be decided',
    )
    challenge.opponent_status = ChallengeRequest.OPPONENT_ACCEPTED
    challenge.opponent_responded_at = timezone.now()
    challenge.status = ChallengeRequest.STATUS_APPROVED          # no admin approval step
    challenge.closed_reason = 'accepted'
    challenge.challenger_rank = check.challenger_rank            # ranks the double-points rule uses
    challenge.opponent_rank = check.opponent_rank
    challenge.decided_at = timezone.now()
    challenge.save(update_fields=['opponent_status', 'opponent_responded_at', 'status', 'closed_reason',
                                  'challenger_rank', 'opponent_rank', 'decided_at'])
    upset_hint = ''
    if not is_top_four(series, check.challenger_rank) and is_top_four(series, check.opponent_rank):
        upset_hint = f' If {challenge.challenger_team.name} wins it earns double points.'
    _notify(challenge.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_APPROVED, 'Challenge accepted',
            f'"{opponent.name}" accepted your challenge. The match is scheduled.{upset_hint}', challenge)
    return match


@transaction.atomic
def decline_challenge(challenge_id: int, user, reason: str = '') -> ChallengeRequest:
    challenge = _locked_open_challenge(challenge_id)
    if challenge.ladder_series_id is None:
        raise LadderError('This is not a ladder challenge.')
    if challenge.opponent_team.team_leader_id != user.id and not user.is_admin:
        raise LadderError('Only the challenged team\'s leader can respond to this challenge.', 'forbidden')
    if challenge.status != ChallengeRequest.STATUS_PENDING:
        raise LadderError('This challenge has already been answered.', 'closed')
    challenge.rejection_reason = (reason or '').strip()
    _close(challenge, 'declined')
    challenge.save(update_fields=['rejection_reason'])
    _notify(challenge.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED, 'Challenge rejected',
            f'"{challenge.opponent_team.name}" rejected your challenge.'
            f'{" Reason: " + challenge.rejection_reason if challenge.rejection_reason else ""}'
            f'{" Your ticket was returned." if challenge.ticket_required else ""}', challenge)
    return challenge


@transaction.atomic
def withdraw_challenge(challenge_id: int, user) -> ChallengeRequest:
    challenge = _locked_open_challenge(challenge_id)
    if challenge.ladder_series_id is None:
        raise LadderError('This is not a ladder challenge.')
    if challenge.challenger_team.team_leader_id != user.id and not user.is_admin:
        raise LadderError('Only the challenging team\'s leader can withdraw this challenge.', 'forbidden')
    if challenge.status != ChallengeRequest.STATUS_PENDING:
        raise LadderError('This challenge is already closed.', 'closed')
    _close(challenge, 'withdrawn', note=f'Withdrawn by {challenge.challenger_team.name}.')
    _notify(challenge.opponent_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED, 'Challenge withdrawn',
            f'"{challenge.challenger_team.name}" withdrew their challenge against your team.', challenge)
    return challenge


@transaction.atomic
def cancel_challenge(challenge_id: int, admin, note='') -> ChallengeRequest:
    challenge = _locked_open_challenge(challenge_id)
    if challenge.status != ChallengeRequest.STATUS_PENDING:
        raise LadderError('This challenge is already closed.', 'closed')
    _close(challenge, 'cancelled', note=note or 'Cancelled by an admin.', decided_by=admin)
    for leader in (challenge.challenger_team.team_leader, challenge.opponent_team.team_leader):
        _notify(leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED, 'Challenge cancelled',
                f'The challenge between "{challenge.challenger_team.name}" and "{challenge.opponent_team.name}" '
                f'was cancelled by an admin.', challenge)
    return challenge


def _close_pending_for_team(series, team_id, reason, note):
    pending = ChallengeRequest.objects.filter(ladder_series=series, status=ChallengeRequest.STATUS_PENDING).filter(
        Q(challenger_team_id=team_id) | Q(opponent_team_id=team_id)
    ).select_related('challenger_team__team_leader', 'opponent_team__team_leader')
    for challenge in pending:
        _close(challenge, reason, note=note)
        for leader in (challenge.challenger_team.team_leader, challenge.opponent_team.team_leader):
            _notify(leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED, 'Challenge closed',
                    f'The challenge between "{challenge.challenger_team.name}" and '
                    f'"{challenge.opponent_team.name}" was closed: {note}', challenge)


# ──────────────────────────────────────────────────────────────────────────
# Results, points, promotion
# ──────────────────────────────────────────────────────────────────────────

def match_winner_id(match: Match):
    summary = cricket.summarize(match)
    winner = summary.get('winner_team') if summary.get('active') else None
    if winner:
        return winner
    a, b = match.team_a_score, match.team_b_score
    if a is None or b is None or a == b:
        return None
    return match.team_a_id if a > b else match.team_b_id


def _is_tie(match: Match) -> bool:
    summary = cricket.summarize(match)
    if summary.get('active') and (summary.get('result_text') or '').lower().startswith('match tied'):
        return True
    return (match.team_a_score is not None and match.team_a_score == match.team_b_score)


def _record_nrr(match: Match, entries: dict):
    summary = cricket.summarize(match)
    if not summary.get('active'):
        return
    for innings in summary.get('innings', {}).values():
        batting, bowling = innings.get('batting_team'), innings.get('bowling_team')
        runs, balls = innings.get('runs', 0), innings.get('legal_balls', 0)
        if batting in entries:
            entries[batting].runs_for += runs
            entries[batting].balls_for += balls
        if bowling in entries:
            entries[bowling].runs_against += runs
            entries[bowling].balls_against += balls


def promote_if_eligible(entry: LadderEntry, rule_targets: dict, zmap: dict) -> bool:
    """Move `entry` up for as long as its points reach the target of its level.
    Does not save — the caller does."""
    moved = False
    while True:
        target = rule_targets[entry.level]
        if entry.points < target:
            break
        if entry.level == CRICKET_LEVEL_STATE:
            if entry.qualified_at is None:
                entry.qualified_at = timezone.now()
                entry.history = list(entry.history) + [
                    {'event': 'state_target_reached', 'points': entry.points, 'at': entry.qualified_at.isoformat()}]
            break
        upcoming = next_level(entry.level)
        if upcoming == CRICKET_LEVEL_ZONE and location_of(entry.village, 'zone', zmap) is None:
            marker = {'event': 'waiting_for_zone'}
            if not entry.history or entry.history[-1].get('event') != 'waiting_for_zone':
                entry.history = list(entry.history) + [dict(marker, points=entry.points,
                                                           at=timezone.now().isoformat())]
            break
        entry.history = list(entry.history) + [{
            'event': 'promoted', 'from': entry.level, 'to': upcoming, 'points': entry.points,
            'at': timezone.now().isoformat()}]
        entry.level = upcoming
        entry.level_since = timezone.now()
        moved = True
    return moved


def apply_match_result(match: Match):
    """Award ladder points for a completed ladder match (once) and promote.

    Safe to call from every place a match can finish: it does nothing for
    non-ladder matches and nothing the second time.
    """
    if not match.ladder_level or not match.series_id:
        return None
    with transaction.atomic():
        m = Match.objects.select_for_update(of=('self',)).select_related('series', 'team_a', 'team_b', 'challenge').get(pk=match.pk)
        if m.ladder_processed_at or m.status != Match.STATUS_COMPLETED:
            return None
        series = m.series
        if is_area(series):
            lock_area_event(series)
            series = TournamentSeries.objects.select_for_update().get(pk=series.pk)
        entries = {e.team_id: e for e in LadderEntry.objects.select_for_update().filter(
            series=series, team_id__in=[m.team_a_id, m.team_b_id])}
        if len(entries) != 2:
            m.ladder_processed_at = timezone.now()
            m.save(update_fields=['ladder_processed_at'])
            return None

        winner_id = match_winner_id(m)
        tie = winner_id is None and _is_tie(m)

        # Ranks at the moment the match was fixed decide whether it was an upset.
        ch = m.challenge
        rank_a = ch.challenger_rank if ch and ch.challenger_rank else None
        rank_b = ch.opponent_rank if ch and ch.opponent_rank else None
        if rank_a is None or rank_b is None:
            zmap_now = zone_map()
            rank_a, _ = rank_in_pool(entries[m.team_a_id], zmap=zmap_now)
            rank_b, _ = rank_in_pool(entries[m.team_b_id], zmap=zmap_now)
        top = {m.team_a_id: is_top_four(series, rank_a), m.team_b_id: is_top_four(series, rank_b)}

        awarded = {m.team_a_id: 0, m.team_b_id: 0}
        upset = False
        if winner_id in entries:
            loser_id = m.team_b_id if winner_id == m.team_a_id else m.team_a_id
            win_points = series.points_for_win
            if not top[winner_id] and top[loser_id]:
                upset = True
                win_points *= series.upset_multiplier
            awarded[winner_id] = win_points
            awarded[loser_id] = series.points_for_loss
            entries[winner_id].won += 1
            entries[loser_id].lost += 1
        elif tie:
            for tid in awarded:
                awarded[tid] = series.points_for_tie
                entries[tid].tied += 1
        else:
            for tid in awarded:
                awarded[tid] = series.points_for_no_result
                entries[tid].no_result += 1

        _record_nrr(m, entries)
        rule_targets = targets_for(series)
        zmap = zone_map()
        promoted = []
        for tid, entry in entries.items():
            entry.played += 1
            entry.points += awarded[tid]
            before = entry.level
            entry.history = list(entry.history) + [{
                'event': 'match', 'match': m.id, 'level': before, 'points_awarded': awarded[tid],
                'result': 'won' if tid == winner_id else ('tied' if tie else ('lost' if winner_id else 'no_result')),
                'upset': upset and tid == winner_id, 'at': timezone.now().isoformat()}]
            # Level tournaments never promote by points: the admin qualifies the top teams instead.
            if not series.hierarchy_level and promote_if_eligible(entry, rule_targets, zmap):
                promoted.append((entry, before))
            entry.save()

        m.ladder_upset = upset
        m.ladder_points = {str(k): v for k, v in awarded.items()}
        m.ladder_processed_at = timezone.now()
        m.save(update_fields=['ladder_upset', 'ladder_points', 'ladder_processed_at'])

        for entry, before in promoted:
            _close_pending_for_team(series, entry.team_id, 'promoted',
                                    f'{entry.team.name} moved up to {level_label(entry.level)}.')
            _notify(entry.team.team_leader, Notification.TYPE_EVENT_CHALLENGE_APPROVED, 'Your team moved up!',
                    f'"{entry.team.name}" reached {entry.points} points and moved from {level_label(before)} '
                    f'to {level_label(entry.level)}.')
        if is_area(series) and not series.finalized_at:
            from . import level_tournaments
            # Promotion is part of the same transaction as awarding points.
            if series.hierarchy_level in AREA_PROMOTION_TARGETS:
                level_tournaments.promote_ready(series, source_match=m)
            else:
                transaction.on_commit(lambda: level_tournaments.maybe_auto_qualify(series))
        elif series.hierarchy_level and not series.finalized_at:
            from . import level_tournaments
            transaction.on_commit(lambda: level_tournaments.maybe_auto_qualify(series))
        return m


@transaction.atomic
def recalculate(series: TournamentSeries) -> int:
    """Re-check every team against the current targets / zones (admin tool)."""
    if is_area(series):
        from . import level_tournaments
        return len(level_tournaments.promote_ready(series))
    if series.hierarchy_level:
        return 0
    rule_targets, zmap, moved = targets_for(series), zone_map(), 0
    for entry in LadderEntry.objects.select_for_update(of=('self',)).filter(series=series).select_related('village__taluk__revenue_division__district'):
        before = entry.level
        if promote_if_eligible(entry, rule_targets, zmap):
            entry.save()
            moved += 1
            _close_pending_for_team(series, entry.team_id, 'promoted',
                                    f'{entry.team.name} moved up to {level_label(entry.level)}.')
        else:
            entry.save(update_fields=['history', 'qualified_at'])
    return moved


# ──────────────────────────────────────────────────────────────────────────
# State: Tamil Nadu top four
# ──────────────────────────────────────────────────────────────────────────

def state_top_four(series: TournamentSeries) -> list:
    pool = rank_entries(_entries(series, level=CRICKET_LEVEL_STATE))
    return pool[:series.top_rank_cutoff]


@transaction.atomic
def finalize_state(series: TournamentSeries, user) -> TournamentSeries:
    locked = TournamentSeries.objects.select_for_update().get(pk=series.pk)
    if not locked.ladder_enabled:
        raise LadderError('This is not a cricket ladder tournament.')
    if locked.finalized_at:
        return locked
    state_entries = list(_entries(locked, level=CRICKET_LEVEL_STATE))
    if len(state_entries) < locked.top_rank_cutoff:
        raise LadderError(f'Only {len(state_entries)} team(s) have reached the Tamil Nadu State level — '
                          f'{locked.top_rank_cutoff} are needed to name the top {locked.top_rank_cutoff}.')
    if Match.objects.filter(series=locked, ladder_level=CRICKET_LEVEL_STATE,
                            status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE]).exists():
        raise LadderError('Finish the State level matches that are still waiting to be played first.')
    locked.finalized_at = timezone.now()
    locked.finalized_by = user
    locked.save(update_fields=['finalized_at', 'finalized_by'])
    for entry in rank_entries(state_entries)[:locked.top_rank_cutoff]:
        _notify(entry.team.team_leader, Notification.TYPE_EVENT_CHALLENGE_APPROVED, 'Tamil Nadu Top 4!',
                f'"{entry.team.name}" finished in the Tamil Nadu top {locked.top_rank_cutoff} of {locked.name}.')
    return locked


@transaction.atomic
def reopen_state(series: TournamentSeries) -> TournamentSeries:
    locked = TournamentSeries.objects.select_for_update().get(pk=series.pk)
    locked.finalized_at = None
    locked.finalized_by = None
    locked.save(update_fields=['finalized_at', 'finalized_by'])
    return locked


# ──────────────────────────────────────────────────────────────────────────
# Read models for the APIs
# ──────────────────────────────────────────────────────────────────────────

def _row(series, entry, rank, targets, zmap):
    village = entry.village
    taluk = village.taluk
    division = taluk.revenue_division
    district = division.district
    zone = zmap.get(district.id)
    target = 0 if is_area(series) and entry.level == 'district' else targets[entry.level]
    return {
        'entry': entry.id, 'rank': rank, 'team': entry.team_id, 'team_name': entry.team.name,
        'team_leader_name': entry.team.team_leader.full_name,
        'level': entry.level, 'level_display': level_label(entry.level),
        'points': entry.points, 'target': target, 'points_to_target': max(target - entry.points, 0),
        'played': entry.played, 'won': entry.won, 'lost': entry.lost, 'tied': entry.tied,
        'no_result': entry.no_result, 'nrr': entry.nrr,
        'top_four': not is_promoted(entry) and is_top_four(series, rank),
        'promoted': is_promoted(entry),
        'state_qualified': entry.qualified_at is not None,
        'tickets': ticket_info(series, entry),
        'village': village.name, 'taluk': taluk.name, 'revenue_division': division.name,
        'district': district.name, 'zone': zone[1] if zone else None,
        'waiting_for_zone': not is_area(series) and entry.level == 'district' and zone is None and entry.points >= targets['district'],
    }


def related_series(series: TournamentSeries) -> list:
    """The tournaments of the same championship this one is connected to: itself, every tournament it qualifies
    into (next level, then the next ...) and every tournament that feeds teams into it (levels below)."""
    seen = {series.id: series}
    up = series
    while up.next_series_id and up.next_series_id not in seen:
        up = up.next_series
        seen[up.id] = up
    stack = [series]
    while stack:
        cur = stack.pop()
        for prev in cur.previous_level_series.all():
            if prev.id not in seen:
                seen[prev.id] = prev
                stack.append(prev)
    return list(seen.values())


def _chain_standings_payload(series, zmap, level=None, location_id=None, max_pools=None) -> dict:
    """Standings of an area tournament: every level tab shows the points table(s) of the connected tournament(s)
    of that level - e.g. a Village Level tournament shows its own table, then the Taluk and Revenue Division tables
    its qualifiers moved into; a District tournament shows every table below it."""
    chain = related_series(series)
    levels = [level] if level else [lv for lv in LEVELS if lv in AREA_LEVELS_ORDER]
    out = []
    for lvl in levels:
        pools = []
        for s in sorted((s for s in chain if s.hierarchy_level == lvl),
                        key=lambda s: ((series_place(s)[1] if series_place(s) else s.name), s.stage == 'final')):
            if location_id is not None and s.id != location_id:
                continue
            ranked = rank_entries(list(active_entries(s)))
            place = series_place(s)
            targets = targets_for(s)
            is_final = lvl == 'district'                       # last level: the table winner is the champion
            pools.append({'location_id': s.id, 'location_name': place[1] if place else s.name,
                          'size': len(ranked), 'promoted_count': _entries(s, qualified_at__isnull=False).count() if not is_final else 0, 'series': s.id, 'series_name': s.name, 'closed': bool(s.finalized_at),
                          'is_final': is_final, 'qualification_count': 1 if is_final else s.qualification_count,
                          'next_series_name': s.next_series.name if s.next_series_id else None,
                          'next_level_display': (None if is_final else level_label(AREA_LEVELS_ORDER[AREA_LEVELS_ORDER.index(lvl) + 1])),
                          'teams': [_row(s, e, i, targets, zmap) for i, e in enumerate(ranked, start=1)]})
        total = len(pools)
        if max_pools is not None:
            pools = pools[:max_pools]
        out.append({'level': lvl, 'level_display': level_label(lvl), 'target_points': 0 if lvl == 'district' else targets_for(series)[lvl],
                    'teams_count': sum(p['size'] for p in pools), 'total_pools': total, 'pools': pools})
    return {'series': series.id, 'top_four_size': top_cutoff(series), 'levels': out}


def standings_payload(series: TournamentSeries, level: Optional[str] = None, location_id: Optional[int] = None,
                      max_pools: Optional[int] = None) -> dict:
    """Ranked pools.  With no `level` every level is returned."""
    zmap = zone_map()
    if series.hierarchy_level and series.hierarchy_level != 'state':
        return _chain_standings_payload(series, zmap, level, location_id, max_pools)
    targets = targets_for(series)
    levels = [level] if level else LEVELS
    out = []
    all_entries = list(_entries(series))
    for lvl in levels:
        pools = {}
        for entry in (e for e in all_entries if e.level == lvl):
            loc = loc_in(series, entry.village, lvl, zmap)
            key = loc[0] if loc else None
            pools.setdefault(key, {'name': loc[1] if loc else 'Unassigned zone', 'entries': []})['entries'].append(entry)
        pool_list = []
        total_pools = len(pools) if location_id is None else sum(1 for k in pools if k == location_id)
        for key, pool in sorted(pools.items(), key=lambda kv: (kv[1]['name'] or '')):
            if location_id is not None and key != location_id:
                continue
            if max_pools is not None and len(pool_list) >= max_pools:
                break
            ranked = rank_entries(pool['entries'])
            pool_list.append({
                'location_id': key, 'location_name': pool['name'], 'size': len(ranked),
                'teams': [_row(series, e, i, targets, zmap) for i, e in enumerate(ranked, start=1)],
            })
        out.append({'level': lvl, 'level_display': level_label(lvl), 'target_points': targets[lvl],
                    'teams_count': sum(p['size'] for p in pool_list), 'total_pools': total_pools, 'pools': pool_list})
    return {'series': series.id, 'top_four_size': series.top_rank_cutoff, 'levels': out}


def my_entry_payload(series: TournamentSeries, team: Team) -> Optional[dict]:
    entry = _entries(series, team=team).first()
    if entry is None:
        return None
    zmap, targets = zone_map(), targets_for(series)
    pool = pool_of(entry, zmap)
    rank, size = rank_in_pool(entry, pool, zmap)
    promoted = is_promoted(entry)
    row = _row(series, entry, 0 if promoted else rank, targets, zmap)
    if promoted:
        move = series.qualifications_out.filter(team=team).order_by('-id').first()
        row['promoted_to_series'] = move.target_series_id if move else series.next_series_id
    loc = loc_in(series, entry.village, entry.level, zmap)
    v = entry.village
    row['location'] = team_location(entry.team, v, entry.level)
    upcoming = None if is_area(series) and entry.level == 'district' else next_level(entry.level)
    row.update({'pool_size': size, 'location_id': series.id if is_area(series) else (loc[0] if loc else None),
                'location_name': loc[1] if loc else None,
                'next_level': upcoming,
                'next_level_display': level_label(upcoming) if upcoming else None,
                'has_unplayed_match': has_unplayed_match(series, team.id)})
    return row


def opponent_options(series: TournamentSeries, team: Team) -> list:
    """Everyone in the team's pool with whether (and how) it can be challenged."""
    me = _entries(series, team=team).first()
    if me is None or is_promoted(me):
        return []
    zmap = zone_map()
    pool = pool_of(me, zmap)
    my_rank, _ = rank_in_pool(me, pool, zmap)
    out = []
    for rank, other in enumerate(pool, start=1):
        if other.team_id == team.id:
            continue
        check = evaluate_challenge(series, team, other.team, zmap=zmap, pool=pool,
                                   challenger_entry=me, opponent_entry=other)
        out.append({
            'rank': rank, 'team': other.team_id, 'team_name': other.team.name,
            'team_leader_name': other.team.team_leader.full_name,
            'points': other.points, 'played': other.played, 'won': other.won, 'lost': other.lost,
            'top_four': is_top_four(series, rank),
            'can_challenge': check.ok, 'reason': check.reason, 'code': check.code,
            'ticket_required': check.ticket_required,
            'rematch_available_on': check.available_on.isoformat() if check.available_on else None,
        })
    return out


def team_location(team, village, level='') -> dict:
    """The full place of a team, straight from the geography tables (shown on registrations and team cards)."""
    if village is None:
        return {'team_name': team.name, 'tournament_level': level_label(level) if level else '',
                'district': None, 'revenue_division': None, 'taluk': None, 'village': None}
    taluk = village.taluk
    division = taluk.revenue_division
    return {'team_name': team.name, 'tournament_level': level_label(level) if level else '',
            'district': division.district.name, 'revenue_division': division.name,
            'taluk': taluk.name, 'village': village.name}


def overview_payload(series: TournamentSeries) -> dict:
    targets = targets_for(series)
    counts = {lvl: 0 for lvl in LEVELS}
    for level in active_entries(series).values_list('level', flat=True):
        counts[level] += 1
    matches = Match.objects.filter(series=series).exclude(ladder_level='')
    return {
        'series': series.id, 'name': series.name, 'finalized': bool(series.finalized_at),
        'levels': [{'level': lvl, 'label': level_label(lvl), 'target_points': 0 if is_area(series) and lvl == 'district' else targets[lvl],
                    'teams': counts[lvl]} for lvl in (AREA_LEVELS if series.hierarchy_level else LEVELS)],
        'teams_total': sum(counts.values()),
        'matches_total': matches.exclude(status=Match.STATUS_CANCELLED).count(),
        'matches_completed': matches.filter(status=Match.STATUS_COMPLETED).count(),
        'matches_open': matches.filter(status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE]).count(),
        'challenges_pending': ChallengeRequest.objects.filter(
            ladder_series=series, status=ChallengeRequest.STATUS_PENDING).count(),
    }


def top_four_payload(series: TournamentSeries) -> dict:
    zmap, targets = zone_map(), targets_for(series)
    state_pool = rank_entries(_entries(series, level=CRICKET_LEVEL_STATE))
    rows = [_row(series, e, i, targets, zmap) for i, e in enumerate(state_pool, start=1)]
    # The Tamil Nadu top players: the accepted squad of every top-N team (leader first).
    top_ids = [r['team'] for r in rows[:series.top_rank_cutoff]]
    order = {'player': 0, 'substitute': 1, 'umpire': 2, 'mentor': 3}
    squads = {}
    members = (TeamMember.objects.filter(team_id__in=top_ids, status=TeamMember.STATUS_ACCEPTED)
               .select_related('user', 'team'))
    for m in members:
        squads.setdefault(m.team_id, []).append({
            'name': m.user.full_name, 'role': m.get_member_type_display(), 'position': m.position,
            'is_leader': m.user_id == m.team.team_leader_id, 'number': m.player_number,
            '_o': (0 if m.user_id == m.team.team_leader_id else 1, order.get(m.member_type, 9), m.joined_at)})
    for row in rows[:series.top_rank_cutoff]:
        row['players'] = [{k: v for k, v in p.items() if k != '_o'}
                          for p in sorted(squads.get(row['team'], []), key=lambda p: p['_o'])]
    return {
        'series': series.id, 'top_four_size': series.top_rank_cutoff,
        'finalized': bool(series.finalized_at),
        'finalized_at': series.finalized_at.isoformat() if series.finalized_at else None,
        'teams_at_state': len(rows), 'top_four': rows[:series.top_rank_cutoff], 'others': rows[series.top_rank_cutoff:],
    }
