"""Best-player lists, built only from COMPLETED matches' ball-by-ball scorecards (Match.scorecard).

Nothing here is stored: every figure is recomputed from the ball history each time, so edits/undo in the live
scorer, and newly completed matches, show up immediately.  Matches from all four tournament levels
(Village, Taluk, Revenue Division, District) are included; ``level=`` narrows to one level.

How the lists are decided (shown on the page too):
  Most Runs ............ highest run total.
  Most Wickets ......... most wickets (bowler's run out never counts), then lower economy.
  Best Batsman ......... batting rating = runs x strike rate / 100 (rewards quick runs), min. 2 innings and 12 balls.
  Best Bowler .......... bowling rating = 25 x wickets + 10 x maidens + (6 x overs - runs conceded), min. 2 overs.
  Best All-Rounder ..... must bat (6+ balls) AND bowl (6+ balls) and take a wicket; rating = runs + 25 x wickets + 10 x maidens.
  Player of the Tournament  runs + 25 x wickets + 10 x maidens + 5 x matches won - the biggest overall impact.
"""
from django.db.models import Q

from . import cricket
from .models import Match, TeamMember, TournamentSeries

LEVELS = ('village', 'taluk', 'revenue_division', 'district')
LEVEL_LABELS = {'village': 'Village Level', 'taluk': 'Taluk Level', 'revenue_division': 'Revenue Division Level',
                'district': 'District Level'}
BALLS = cricket.BALLS_PER_OVER

CATEGORIES = [
    ('player_of_tournament', 'Player of the Tournament', 'rating_pot',
     'Runs + 25 x wickets + 10 x maidens + 5 x matches won'),
    ('best_batsman', 'Best Batsman', 'rating_bat', 'Runs x strike rate / 100 (min. 2 innings, 12 balls faced)'),
    ('best_bowler', 'Best Bowler', 'rating_bowl',
     '25 x wickets + 10 x maidens + runs saved against 6 an over (min. 2 overs)'),
    ('best_all_rounder', 'Best All-Rounder', 'rating_ar',
     'Bats and bowls and takes a wicket: runs + 25 x wickets + 10 x maidens'),
    ('most_runs', 'Most Runs', 'runs', 'Total runs scored'),
    ('most_wickets', 'Most Wickets', 'wickets', 'Total wickets taken'),
]


def completed_scorecard_matches(event_id=None, series_ids=None, level=None, team_id=None):
    qs = (Match.objects.filter(status=Match.STATUS_COMPLETED, series__hierarchy_level__in=LEVELS)
          .select_related('series', 'team_a', 'team_b').order_by('date', 'id'))
    if event_id is not None:
        qs = qs.filter(series__event_id=event_id)
    if series_ids is not None:
        qs = qs.filter(series_id__in=series_ids)
    if level:
        qs = qs.filter(series__hierarchy_level=level)
    if team_id is not None:
        qs = qs.filter(Q(team_a_id=team_id) | Q(team_b_id=team_id))
    return [m for m in qs if (m.scorecard or {}).get('innings')]


def match_winner(match):
    """Winning team id of a completed match (scorecard result first, then the final scores); None = tie / no result."""
    sc = match.scorecard or {}
    if sc.get('winner_team'):
        return sc['winner_team']
    a, b = match.team_a_score, match.team_b_score
    if a is None or b is None or a == b:
        return None
    return match.team_a_id if a > b else match.team_b_id


def _blank(pid):
    return {'player_id': pid, 'team_id': None, 'matches': set(), 'won_matches': set(), 'by_level': {},
            'bat_innings': 0, 'not_outs': 0, 'runs': 0, 'balls': 0, 'fours': 0, 'sixes': 0, 'highest': 0,
            'highest_not_out': False, 'fifties': 0,
            'bowl_innings': 0, 'bowl_balls': 0, 'runs_conceded': 0, 'wickets': 0, 'maidens': 0,
            'best_w': 0, 'best_r': None}


def _level_bucket(stat, level):
    return stat['by_level'].setdefault(level, {'matches': set(), 'runs': 0, 'balls': 0, 'wickets': 0,
                                               'bowl_balls': 0, 'runs_conceded': 0})


def aggregate(matches):
    """``{player_id: raw totals}`` over the given completed matches."""
    players = {}
    roster_cache = {}

    def roster(team_id):
        if team_id not in roster_cache:
            roster_cache[team_id] = cricket._unique_roster_ids_by_name(team_id)
        return roster_cache[team_id]

    for match in matches:
        level = match.series.hierarchy_level
        winner = match_winner(match)
        for inn in (match.scorecard.get('innings') or {}).values():
            stats = cricket.compute_innings_stats(inn)
            batting_team, bowling_team = inn.get('batting_team'), inn.get('bowling_team')
            for row in stats['batter_stats']:
                pid = cricket._resolve_legacy_id(row.get('player_id'), row.get('name'), roster(batting_team))
                if pid is None:
                    continue
                p = players.setdefault(pid, _blank(pid))
                p['team_id'] = p['team_id'] or batting_team
                p['matches'].add(match.id)
                lv = _level_bucket(p, level)
                lv['matches'].add(match.id)
                if winner == batting_team:
                    p['won_matches'].add(match.id)
                p['bat_innings'] += 1
                p['runs'] += row['runs']
                p['balls'] += row['balls']
                p['fours'] += row['fours']
                p['sixes'] += row['sixes']
                lv['runs'] += row['runs']
                lv['balls'] += row['balls']
                if not row['out']:
                    p['not_outs'] += 1
                if row['runs'] > p['highest'] or (row['runs'] == p['highest'] and not row['out']):
                    p['highest'], p['highest_not_out'] = row['runs'], not row['out']
                if row['runs'] >= 50:
                    p['fifties'] += 1
            for row in stats['bowler_stats']:
                pid = cricket._resolve_legacy_id(row.get('player_id'), row.get('name'), roster(bowling_team))
                if pid is None or not row['balls']:
                    continue
                p = players.setdefault(pid, _blank(pid))
                p['team_id'] = p['team_id'] or bowling_team
                p['matches'].add(match.id)
                lv = _level_bucket(p, level)
                lv['matches'].add(match.id)
                if winner == bowling_team:
                    p['won_matches'].add(match.id)
                p['bowl_innings'] += 1
                p['bowl_balls'] += row['balls']
                p['runs_conceded'] += row['runs']
                p['wickets'] += row['wickets']
                p['maidens'] += row['maidens']
                lv['bowl_balls'] += row['balls']
                lv['runs_conceded'] += row['runs']
                lv['wickets'] += row['wickets']
                if row['wickets'] > p['best_w'] or (row['wickets'] == p['best_w'] and
                                                    (p['best_r'] is None or row['runs'] < p['best_r'])):
                    p['best_w'], p['best_r'] = row['wickets'], row['runs']
    return players


def _overs(balls):
    return f'{balls // BALLS}.{balls % BALLS}'


def _finish(p):
    """Add the derived figures and ratings to one player's totals."""
    outs = p['bat_innings'] - p['not_outs']
    sr = round(p['runs'] / p['balls'] * 100, 2) if p['balls'] else 0.0
    overs = p['bowl_balls'] / BALLS
    economy = round(p['runs_conceded'] / overs, 2) if p['bowl_balls'] else None
    wins = len(p['won_matches'])
    out = {
        'player_id': p['player_id'], 'team_id': p['team_id'], 'matches': len(p['matches']), 'wins': wins,
        'innings': p['bat_innings'], 'runs': p['runs'], 'balls': p['balls'], 'fours': p['fours'],
        'sixes': p['sixes'], 'not_outs': p['not_outs'], 'fifties': p['fifties'],
        'highest': p['highest'], 'highest_not_out': p['highest_not_out'],
        'average': round(p['runs'] / outs, 2) if outs else None, 'strike_rate': sr,
        'bowl_innings': p['bowl_innings'], 'overs': _overs(p['bowl_balls']), 'bowl_balls': p['bowl_balls'],
        'runs_conceded': p['runs_conceded'], 'wickets': p['wickets'], 'maidens': p['maidens'], 'economy': economy,
        'best_bowling': f"{p['best_w']}/{p['best_r']}" if p['best_r'] is not None else None,
        'bowling_average': round(p['runs_conceded'] / p['wickets'], 2) if p['wickets'] else None,
        'by_level': {lv: {'level_display': LEVEL_LABELS[lv], 'matches': len(b['matches']), 'runs': b['runs'],
                          'balls': b['balls'], 'wickets': b['wickets'], 'overs': _overs(b['bowl_balls']),
                          'runs_conceded': b['runs_conceded']}
                     for lv, b in sorted(p['by_level'].items(), key=lambda kv: LEVELS.index(kv[0]))},
    }
    out['rating_bat'] = round(p['runs'] * sr / 100, 1) if p['bat_innings'] >= 2 and p['balls'] >= 12 else None
    out['rating_bowl'] = (round(25 * p['wickets'] + 10 * p['maidens'] + (6 * overs - p['runs_conceded']), 1)
                          if p['bowl_balls'] >= 2 * BALLS else None)
    allround = p['balls'] >= 6 and p['bowl_balls'] >= 6 and p['wickets'] >= 1 and p['runs'] >= 1
    out['rating_ar'] = round(p['runs'] + 25 * p['wickets'] + 10 * p['maidens'], 1) if allround else None
    out['rating_pot'] = round(p['runs'] + 25 * p['wickets'] + 10 * p['maidens'] + 5 * wins, 1)
    return out


def _decorate(rows):
    """Attach name / team / village to every row (one query per kind, not per player)."""
    from . import ladder
    members = {m.id: m for m in TeamMember.objects.filter(id__in=[r['player_id'] for r in rows])
               .select_related('user', 'team__team_leader__area__village__taluk__revenue_division__district')}
    for r in rows:
        m = members.get(r['player_id'])
        r['name'] = m.user.full_name if m else f"Player #{r['player_id']}"
        team = m.team if m else None
        r['team_id'] = team.id if team else r['team_id']
        r['team_name'] = team.name if team else None
        village = ladder.team_village(team) if team else None
        r['village'] = village.name if village else None
        r['taluk'] = village.taluk.name if village else None
        r['position'] = (m.position or None) if m else None
    return rows


def best_players(matches, top=10):
    """The six lists.  Every list holds up to `top` players, best first, each with the full stat line."""
    totals = aggregate(matches)
    rows = [_finish(p) for p in totals.values()]
    _decorate(rows)
    lists = {}
    for key, title, field, how in CATEGORIES:
        pool = [r for r in rows if r.get(field) not in (None, 0)] if field in ('runs', 'wickets') \
            else [r for r in rows if r.get(field) is not None]
        pool.sort(key=lambda r: (-r[field], -r['runs'], -r['wickets'], r['name']) if field != 'wickets'
                  else (-r['wickets'], r['economy'] if r['economy'] is not None else 99, -r['runs'], r['name']))
        lists[key] = {'key': key, 'title': title, 'metric': field, 'how': how,
                      'players': [dict(r, rank=i, score=r[field]) for i, r in enumerate(pool[:top], start=1)]}
    return {'matches_counted': len(matches), 'players_counted': len(rows), 'categories': lists,
            'order': [c[0] for c in CATEGORIES]}


def series_scope(series):
    """All four levels of the championship the series belongs to = every level tournament of the same event."""
    return TournamentSeries.objects.filter(event_id=series.event_id, ladder_enabled=True,
                                           hierarchy_level__in=LEVELS).values_list('id', flat=True)


def best_players_for_series(series, level=None, top=10, pool=None):
    """`pool`: one level tournament's id - only that points table's matches (the section under a standings table)."""
    ids = list(series_scope(series))
    if pool is not None:
        ids = [i for i in ids if i == pool]
    matches = completed_scorecard_matches(series_ids=ids, level=level)
    out = best_players(matches, top=top)
    out.update({'series': series.id, 'event': series.event_id, 'level': level or 'all', 'pool': pool,
                'levels': [{'key': 'all', 'label': 'All four levels'}] + [{'key': k, 'label': LEVEL_LABELS[k]} for k in LEVELS],
                'matches_by_level': {k: sum(1 for m in matches if m.series.hierarchy_level == k) for k in LEVELS}
                if not level else {level: len(matches)}})
    return out


def player_card(series, player_id):
    """One player's full line across the four levels (opened from the Best Players lists)."""
    matches = completed_scorecard_matches(series_ids=list(series_scope(series)))
    totals = aggregate(matches)
    if player_id not in totals:
        return None
    row = _finish(totals[player_id])
    _decorate([row])
    return row
