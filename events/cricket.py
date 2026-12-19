"""Cricket ball-by-ball scoring stored inside Match.scorecard.

Only the Live Score flow uses this module. Existing tournament/team/stage flows
are deliberately untouched. Every derived value is rebuilt from ball history,
so edit/undo cannot leave totals, wickets, overs, strike or player figures stale.

New scorecards persist the existing TeamMember id beside each player name. Names
remain in the JSON for display/backwards compatibility with older scorecards,
but player identity for new scoring is the registered team-member id.
"""

RUN_EVENTS = {'0': 0, '1': 1, '2': 2, '3': 3, '4': 4, '6': 6}
EXTRA_EVENTS = {'wd', 'nb', 'b', 'lb'}
WICKET_EVENT = 'w'
ALL_EVENTS = set(RUN_EVENTS) | EXTRA_EVENTS | {WICKET_EVENT}
WICKET_TYPES = ['Bowled', 'Caught', 'LBW', 'Run Out', 'Stumped', 'Hit Wicket', 'Other']
BALLS_PER_OVER = 6
MAX_WICKETS = 10
# The levels a scorer can pick in Live Match Setup (same names as the ladder levels, see ladder.level_label).
TOURNAMENT_LEVELS = ['Village Level', 'Taluk Level', 'Revenue Division Level', 'District Level']
# Older matches / tournaments may still carry these - they stay valid and readable but are no longer offered.
LEGACY_TOURNAMENT_LEVELS = ['Sub-District Level', 'College Level', 'Local Level']
ACCEPTED_TOURNAMENT_LEVELS = TOURNAMENT_LEVELS + LEGACY_TOURNAMENT_LEVELS


def event_label(event):
    return {
        '0': '0', '1': '1', '2': '2', '3': '3', '4': '4', '6': '6',
        'wd': 'Wide', 'nb': 'No Ball', 'b': 'Bye', 'lb': 'Leg Bye', 'w': 'Wicket',
    }.get(event, event)


def _clean_id(value):
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ref(player_id=None, name=None):
    return {'id': _clean_id(player_id), 'name': name or None}


def _read_ref(container, prefix):
    return _ref(container.get(f'{prefix}_id'), container.get(prefix))


def _opening_ref(innings, prefix):
    player_id = innings.get(f'opening_{prefix}_id')
    name = innings.get(f'opening_{prefix}')
    if player_id in (None, '') and not name:
        player_id = innings.get(f'{prefix}_id')
        name = innings.get(prefix)
    return _ref(player_id, name)


def _ref_key(player):
    if not player:
        return None
    if player.get('id') is not None:
        return ('id', int(player['id']))
    if player.get('name'):
        return ('name', player['name'])
    return None


def _same_player(a, b):
    ka, kb = _ref_key(a), _ref_key(b)
    return ka is not None and kb is not None and ka == kb


def _has_player(player):
    return _ref_key(player) is not None


def _write_ref(container, prefix, player):
    player = player or _ref()
    container[f'{prefix}_id'] = player.get('id')
    container[prefix] = player.get('name')


def build_ball(
    event,
    batsman=None,
    bowler=None,
    out_batsman=None,
    wicket_type=None,
    new_batsman=None,
    *,
    batsman_id=None,
    bowler_id=None,
    out_batsman_id=None,
    new_batsman_id=None,
):
    if event in RUN_EVENTS:
        runs, legal, extra_type = RUN_EVENTS[event], True, None
    elif event in EXTRA_EVENTS:
        # One tap is one extra run. Wide/No Ball are not legal deliveries;
        # Bye/Leg Bye are legal deliveries and count toward the over.
        runs, legal, extra_type = 1, event in ('b', 'lb'), event
    elif event == WICKET_EVENT:
        runs, legal, extra_type = 0, True, None
    else:
        raise ValueError(f'Unknown scoring event "{event}".')

    return {
        'event': event,
        'label': event_label(event),
        'runs': runs,
        'legal': legal,
        'extra_type': extra_type,
        'wicket': event == WICKET_EVENT,
        'batsman_id': _clean_id(batsman_id),
        'batsman': batsman,
        'bowler_id': _clean_id(bowler_id),
        'bowler': bowler,
        'out_batsman_id': _clean_id(out_batsman_id) if event == WICKET_EVENT else None,
        'out_batsman': out_batsman if event == WICKET_EVENT else None,
        'wicket_type': (wicket_type or None) if event == WICKET_EVENT else None,
        'new_batsman_id': _clean_id(new_batsman_id) if event == WICKET_EVENT else None,
        'new_batsman': (new_batsman or None) if event == WICKET_EVENT else None,
    }


def annotate_history(history):
    """Attach cricket over.ball notation without mutating persisted history.

    Illegal deliveries intentionally reuse the same displayed ball number as
    the next legal delivery (e.g. 1.5 Wide, then 1.5 legal ball).
    """
    legal_count, annotated = 0, []
    for index, ball in enumerate(history):
        if ball.get('legal'):
            legal_count += 1
            over, ball_no = (legal_count - 1) // BALLS_PER_OVER + 1, (legal_count - 1) % BALLS_PER_OVER + 1
        else:
            over, ball_no = legal_count // BALLS_PER_OVER + 1, legal_count % BALLS_PER_OVER + 1
        annotated.append({**ball, 'index': index, 'over_ball': f'{over}.{ball_no}'})
    return annotated


def _swap(a, b):
    return b, a


def _replay_positions(innings, rewrite_history=False):
    """Replay strike from the opening pair using registered player ids.

    Older scorecards that only contain names remain supported: when no id is
    stored, identity falls back to the historical name. Editing a ball rewrites
    downstream striker assignments while retaining each ball's bowler record.
    """
    striker = _opening_ref(innings, 'striker')
    non_striker = _opening_ref(innings, 'non_striker')
    history = innings.get('history', [])
    legal_count = 0
    last_bowler = _ref()

    for ball in history:
        # Preserve the explicitly recorded Run Out/Other victim before the
        # delivery batter is rewritten.  For striker-only dismissals, an edit
        # to an earlier ball can change who is actually facing this delivery,
        # so the dismissed player must follow the replayed striker as well.
        stored_out = _read_ref(ball, 'out_batsman')
        if rewrite_history and _has_player(striker):
            _write_ref(ball, 'batsman', striker)

        delivery_bowler = _read_ref(ball, 'bowler')
        if _has_player(delivery_bowler):
            last_bowler = delivery_bowler

        event = ball.get('event')
        if event == WICKET_EVENT:
            wicket_type = ball.get('wicket_type')
            if wicket_type not in ('Run Out', 'Other'):
                out_player = striker
            elif _same_player(stored_out, striker) or _same_player(stored_out, non_striker):
                out_player = stored_out
            else:
                # A historical Run Out/Other victim can cease to be active
                # after an earlier edit.  Keep the history valid and
                # deterministic by applying that wicket to the replayed
                # striker instead of leaving a stale/unregistered position.
                out_player = striker
            if rewrite_history and _has_player(out_player):
                _write_ref(ball, 'out_batsman', out_player)

            incoming = _read_ref(ball, 'new_batsman')

            # Most dismissals remove striker. Run Out/Other can remove the
            # non-striker; validation of the edited delivery is done in
            # views.py and downstream state is rebuilt here.
            if _same_player(out_player, non_striker):
                if _has_player(incoming):
                    non_striker = incoming
            elif _has_player(incoming):
                striker = incoming
        else:
            # Odd completed runs swap strike. A Bye/Leg Bye button represents
            # one completed run. Wide/No Ball buttons do not change strike.
            if event in ('1', '3', 'b', 'lb'):
                striker, non_striker = _swap(striker, non_striker)

        if ball.get('legal'):
            legal_count += 1
            if legal_count % BALLS_PER_OVER == 0:
                striker, non_striker = _swap(striker, non_striker)

    return striker, non_striker, legal_count, last_bowler


def state_before_ball(innings, index):
    """Return live player refs + stats immediately before history[index]."""
    history = innings.get('history', [])
    if index < 0 or index > len(history):
        raise ValueError('That ball does not exist in the current innings.')
    temp = {**innings, 'history': [dict(ball) for ball in history[:index]], 'completed': False}
    striker, non_striker, _, _ = _replay_positions(temp, rewrite_history=False)
    stats = compute_innings_stats(temp)
    return striker, non_striker, stats


def reconcile_innings(innings):
    """Rebuild current strike/bowler state from persisted ball history."""
    history = innings.get('history', [])

    # Backwards compatibility for scorecards created before opening_* and ids.
    if not innings.get('opening_striker') and innings.get('opening_striker_id') in (None, ''):
        first = history[0] if history else {}
        innings['opening_striker'] = first.get('batsman') or innings.get('striker')
        innings['opening_striker_id'] = first.get('batsman_id') or innings.get('striker_id')
    if not innings.get('opening_non_striker') and innings.get('opening_non_striker_id') in (None, ''):
        opener = _opening_ref(innings, 'striker')
        different = next(
            (
                _read_ref(ball, 'batsman')
                for ball in history
                if _has_player(_read_ref(ball, 'batsman')) and not _same_player(_read_ref(ball, 'batsman'), opener)
            ),
            None,
        )
        if different:
            _write_ref(innings, 'opening_non_striker', different)
        else:
            innings['opening_non_striker'] = innings.get('non_striker')
            innings['opening_non_striker_id'] = innings.get('non_striker_id')
    if not innings.get('opening_bowler') and innings.get('opening_bowler_id') in (None, ''):
        first = history[0] if history else {}
        innings['opening_bowler'] = first.get('bowler') or innings.get('bowler')
        innings['opening_bowler_id'] = first.get('bowler_id') or innings.get('bowler_id')

    striker, non_striker, legal_count, last_bowler = _replay_positions(innings, rewrite_history=True)
    _write_ref(innings, 'striker', striker)
    _write_ref(innings, 'non_striker', non_striker)
    if _has_player(last_bowler):
        _write_ref(innings, 'bowler', last_bowler)
    elif _has_player(_opening_ref(innings, 'bowler')):
        _write_ref(innings, 'bowler', _opening_ref(innings, 'bowler'))

    innings['awaiting_bowler'] = bool(legal_count and legal_count % BALLS_PER_OVER == 0 and not innings.get('completed'))
    return innings


def _stat_key(player):
    key = _ref_key(player)
    if key is None:
        return 'unknown'
    return f'{key[0]}:{key[1]}'


def _dismissal_text(wicket_type, bowler):
    b = f' b {bowler}' if bowler and bowler != 'Unknown' else ''
    return {
        'Bowled': f'b {bowler}' if b else 'bowled',
        'Caught': f'caught{b}',
        'LBW': f'lbw{b}',
        'Stumped': f'st{b}',
        'Hit Wicket': f'hit wicket{b}',
        'Run Out': 'run out',
    }.get(wicket_type, 'out')


def compute_innings_stats(innings):
    history = innings.get('history', [])
    runs = wickets = legal_balls = 0
    extras = {'wd': 0, 'nb': 0, 'b': 0, 'lb': 0}
    batter_map, bowler_map = {}, {}

    def ensure_batter(player):
        if not _has_player(player):
            return None
        key = _stat_key(player)
        batter_map.setdefault(key, {
            'player_id': player.get('id'), 'name': player.get('name') or 'Unknown',
            'runs': 0, 'balls': 0, 'fours': 0, 'sixes': 0, 'out': False,
        })
        # Fill an id/name discovered later in a backwards-compatible record.
        if batter_map[key].get('player_id') is None and player.get('id') is not None:
            batter_map[key]['player_id'] = player.get('id')
        return batter_map[key]

    def ensure_bowler(player):
        if not _has_player(player):
            player = _ref(None, 'Unknown')
        key = _stat_key(player)
        bowler_map.setdefault(key, {
            'player_id': player.get('id'), 'name': player.get('name') or 'Unknown',
            'balls': 0, 'runs': 0, 'wickets': 0, 'maidens': 0,
        })
        return key, bowler_map[key]

    # Openers appear in the scorecard before facing a delivery.
    ensure_batter(_opening_ref(innings, 'striker'))
    ensure_batter(_opening_ref(innings, 'non_striker'))

    # (bowler identity, over index) -> conceded runs / legal balls.
    bowler_over_runs, bowler_over_legal = {}, {}
    last_wicket = None
    fall_of_wickets = []
    partnership_runs = partnership_balls = 0

    for ball in history:
        over_index = legal_balls // BALLS_PER_OVER
        ball_runs = int(ball.get('runs', 0) or 0)
        runs += ball_runs
        if ball.get('extra_type'):
            extras[ball['extra_type']] = extras.get(ball['extra_type'], 0) + ball_runs

        batter_ref = _read_ref(ball, 'batsman')
        if not _has_player(batter_ref):
            batter_ref = _ref(None, 'Unknown')
        bowler_ref = _read_ref(ball, 'bowler')
        if not _has_player(bowler_ref):
            bowler_ref = _ref(None, 'Unknown')
        incoming_ref = _read_ref(ball, 'new_batsman')

        be = ensure_batter(batter_ref)
        ensure_batter(incoming_ref)
        bowler_key, bo = ensure_bowler(bowler_ref)

        if ball.get('event') in RUN_EVENTS:
            be['runs'] += ball_runs
            if ball.get('event') == '4':
                be['fours'] += 1
            if ball.get('event') == '6':
                be['sixes'] += 1

        # Wide and No Ball buttons are illegal deliveries and do not consume a
        # legal ball/ball faced. Bye/Leg Bye are legal balls but no batter runs.
        if ball.get('event') not in ('wd', 'nb'):
            be['balls'] += 1
            partnership_balls += 1
        partnership_runs += ball_runs

        conceded = ball_runs if ball.get('extra_type') not in ('b', 'lb') else 0
        bo['runs'] += conceded
        over_key = (bowler_key, over_index)
        bowler_over_runs[over_key] = bowler_over_runs.get(over_key, 0) + conceded

        if ball.get('legal'):
            legal_balls += 1
            bo['balls'] += 1
            bowler_over_legal[over_key] = bowler_over_legal.get(over_key, 0) + 1

        if ball.get('wicket'):
            wickets += 1
            if ball.get('wicket_type') != 'Run Out':
                bo['wickets'] += 1
            out_ref = _read_ref(ball, 'out_batsman')
            if not _has_player(out_ref):
                out_ref = batter_ref
            oe = ensure_batter(out_ref)
            oe['out'] = True
            oe['dismissal'] = _dismissal_text(ball.get('wicket_type'), bowler_ref.get('name'))
            fall_of_wickets.append({
                'wicket': wickets, 'batsman': out_ref.get('name') or 'Unknown',
                'score': runs, 'batsman_runs': oe['runs'],
                'overs_display': f'{legal_balls // BALLS_PER_OVER}.{legal_balls % BALLS_PER_OVER}',
            })
            last_wicket = {
                'player_id': out_ref.get('id'),
                'batsman': out_ref.get('name') or 'Unknown',
                'batsman_runs': oe['runs'],
                'batsman_balls': oe['balls'],
                'bowler_id': bowler_ref.get('id'),
                'bowler': bowler_ref.get('name') or 'Unknown',
                'team_score': runs,
                'team_wickets': wickets,
                'overs_display': f'{legal_balls // BALLS_PER_OVER}.{legal_balls % BALLS_PER_OVER}',
            }
            partnership_runs = partnership_balls = 0

    batter_stats = list(batter_map.values())
    bowler_stats = list(bowler_map.values())

    for stat in batter_stats:
        stat['sr'] = round(stat['runs'] / stat['balls'] * 100, 2) if stat['balls'] else 0.0

    for key, stat in bowler_map.items():
        stat['economy'] = round(stat['runs'] / (stat['balls'] / BALLS_PER_OVER), 2) if stat['balls'] else 0.0
        stat['maidens'] = sum(
            1
            for (bowler_key, over_idx), legal in bowler_over_legal.items()
            if bowler_key == key
            and legal == BALLS_PER_OVER
            and bowler_over_runs.get((bowler_key, over_idx), 0) == 0
        )

    # Legacy maps are kept for older frontend/history consumers. New Live
    # Score uses the id-aware batter_stats/bowler_stats arrays.
    batsmen = {stat['name']: {k: v for k, v in stat.items() if k not in ('player_id', 'name')} for stat in batter_stats}
    bowlers = {stat['name']: {k: v for k, v in stat.items() if k not in ('player_id', 'name')} for stat in bowler_stats}

    overs_display = f'{legal_balls // BALLS_PER_OVER}.{legal_balls % BALLS_PER_OVER}'
    overs_float = legal_balls / BALLS_PER_OVER
    return {
        'runs': runs,
        'wickets': wickets,
        'legal_balls': legal_balls,
        'overs_display': overs_display,
        'run_rate': round(runs / overs_float, 2) if legal_balls else 0.0,
        'extras': extras,
        'total_extras': sum(extras.values()),
        'batsmen': batsmen,
        'bowlers': bowlers,
        'batter_stats': batter_stats,
        'bowler_stats': bowler_stats,
        'all_out': wickets >= MAX_WICKETS,
        'last_wicket': last_wicket,
        'fall_of_wickets': fall_of_wickets,
        'partnership': {'runs': partnership_runs, 'balls': partnership_balls},
    }


def _player_statuses(match, innings, stats):
    from .models import TeamMember

    team_id = innings.get('batting_team')
    rows = TeamMember.objects.filter(
        team_id=team_id, status=TeamMember.STATUS_ACCEPTED
    ).select_related('user')

    stat_by_id = {s.get('player_id'): s for s in stats.get('batter_stats', []) if s.get('player_id') is not None}
    stat_by_name = {s.get('name'): s for s in stats.get('batter_stats', [])}
    current_ids = {innings.get('striker_id'), innings.get('non_striker_id')} - {None}
    current_names = {innings.get('striker'), innings.get('non_striker')} - {None}

    out = []
    for member in rows:
        if member.member_type not in (TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE):
            continue
        name = member.user.full_name
        stat = stat_by_id.get(member.id) or stat_by_name.get(name) or {}
        if member.member_type == TeamMember.TYPE_SUBSTITUTE:
            player_status = 'Substitute'
        elif stat.get('out'):
            player_status = 'Out'
        elif member.id in current_ids or (not current_ids and name in current_names):
            player_status = 'Batting'
        else:
            player_status = 'Not Batted'
        out.append({
            'player_id': member.id,
            'user': member.user_id,
            'name': name,
            'member_type': member.member_type,
            'status': player_status,
        })
    return out




def _unique_roster_ids_by_name(team_id):
    """Read-only compatibility map for old scorecards that stored names only."""
    from .models import TeamMember

    rows = TeamMember.objects.filter(
        team_id=team_id,
        status=TeamMember.STATUS_ACCEPTED,
        member_type__in=(TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE),
    ).select_related('user')
    grouped = {}
    for member in rows:
        grouped.setdefault(member.user.full_name, []).append(member.id)
    return {name: ids[0] for name, ids in grouped.items() if len(ids) == 1}


def _resolve_legacy_id(stored_id, name, name_map):
    return _clean_id(stored_id) or (name_map.get(name) if name else None)


def summarize(match):
    sc = match.scorecard or {}
    innings_raw = sc.get('innings') or {}
    if not innings_raw:
        return {'active': False}

    current_key = str(sc.get('current_innings', 1))
    result = {
        'active': True,
        'current_innings': int(current_key),
        'target': sc.get('target'),
        'winner_team': sc.get('winner_team'),
        'result_text': sc.get('result_text'),
        'max_overs': sc.get('max_overs'),
        'tournament_level': sc.get('tournament_level'),
        'toss': sc.get('toss'),
        'toss_text': toss_text(match, sc.get('toss')),
        'innings': {},
    }

    roster_maps = {}
    for team_id in {match.team_a_id, match.team_b_id}:
        roster_maps[team_id] = _unique_roster_ids_by_name(team_id)

    for key, inn in innings_raw.items():
        # GET never rewrites persisted scorecards. For old name-only history we
        # expose a unique registered TeamMember id in the response when it can
        # be resolved safely; ambiguous duplicate names are deliberately left
        # without an id instead of guessing.
        batting_map = roster_maps.get(inn.get('batting_team'), {})
        bowling_map = roster_maps.get(inn.get('bowling_team'), {})
        stats = compute_innings_stats(inn)

        for row in stats.get('batter_stats', []):
            row['player_id'] = _resolve_legacy_id(row.get('player_id'), row.get('name'), batting_map)
        for row in stats.get('bowler_stats', []):
            row['player_id'] = _resolve_legacy_id(row.get('player_id'), row.get('name'), bowling_map)
        if stats.get('last_wicket'):
            lw = stats['last_wicket']
            lw['player_id'] = _resolve_legacy_id(lw.get('player_id'), lw.get('batsman'), batting_map)
            lw['bowler_id'] = _resolve_legacy_id(lw.get('bowler_id'), lw.get('bowler'), bowling_map)

        history = annotate_history(inn.get('history', []))
        for ball in history:
            ball['batsman_id'] = _resolve_legacy_id(ball.get('batsman_id'), ball.get('batsman'), batting_map)
            ball['bowler_id'] = _resolve_legacy_id(ball.get('bowler_id'), ball.get('bowler'), bowling_map)
            ball['out_batsman_id'] = _resolve_legacy_id(ball.get('out_batsman_id'), ball.get('out_batsman'), batting_map)
            ball['new_batsman_id'] = _resolve_legacy_id(ball.get('new_batsman_id'), ball.get('new_batsman'), batting_map)

        entry = {
            'batting_team': inn.get('batting_team'),
            'bowling_team': inn.get('bowling_team'),
            'opening_striker_id': _resolve_legacy_id(inn.get('opening_striker_id'), inn.get('opening_striker'), batting_map),
            'opening_striker': inn.get('opening_striker') or inn.get('striker'),
            'opening_non_striker_id': _resolve_legacy_id(inn.get('opening_non_striker_id'), inn.get('opening_non_striker'), batting_map),
            'opening_non_striker': inn.get('opening_non_striker') or inn.get('non_striker'),
            'opening_bowler_id': _resolve_legacy_id(inn.get('opening_bowler_id'), inn.get('opening_bowler'), bowling_map),
            'opening_bowler': inn.get('opening_bowler') or inn.get('bowler'),
            'striker_id': _resolve_legacy_id(inn.get('striker_id'), inn.get('striker'), batting_map),
            'striker': inn.get('striker'),
            'non_striker_id': _resolve_legacy_id(inn.get('non_striker_id'), inn.get('non_striker'), batting_map),
            'non_striker': inn.get('non_striker'),
            'bowler_id': _resolve_legacy_id(inn.get('bowler_id'), inn.get('bowler'), bowling_map),
            'bowler': inn.get('bowler'),
            'previous_bowler_id': _resolve_legacy_id(inn.get('previous_bowler_id'), inn.get('previous_bowler'), bowling_map),
            'previous_bowler': inn.get('previous_bowler'),
            'awaiting_bowler': inn.get('awaiting_bowler', False),
            'completed': inn.get('completed', False),
            'history': history,
            **stats,
            'score_string': f"{stats['runs']}/{stats['wickets']} ({stats['overs_display']} overs)",
        }
        entry['player_statuses'] = _player_statuses(match, inn, stats)

        if int(key) == 2 and result['target'] is not None:
            entry['required_runs'] = max(result['target'] - stats['runs'], 0)
            max_overs = result.get('max_overs')
            balls_remaining = max(max_overs * BALLS_PER_OVER - stats['legal_balls'], 0) if max_overs else None
            entry['balls_remaining'] = balls_remaining
            entry['required_run_rate'] = (
                round(entry['required_runs'] / (balls_remaining / BALLS_PER_OVER), 2)
                if balls_remaining and entry['required_runs']
                else (0.0 if entry['required_runs'] == 0 else None)
            )
        result['innings'][key] = entry
    return result


def _complete_if_limit(sc, innings, current_key):
    stats = compute_innings_stats(innings)
    max_overs = sc.get('max_overs')
    overs_complete = bool(max_overs and stats['legal_balls'] >= max_overs * BALLS_PER_OVER)
    if stats['all_out'] or overs_complete:
        innings['completed'] = True
        innings['awaiting_bowler'] = False
        if current_key == '1':
            sc['target'] = stats['runs'] + 1
    return stats


def apply_ball(
    match,
    event,
    *,
    batsman_id=None,
    batsman=None,
    bowler_id=None,
    bowler=None,
    out_batsman_id=None,
    out_batsman=None,
    wicket_type=None,
    new_batsman_id=None,
    new_batsman=None,
):
    sc = match.scorecard or {}
    current_key = str(sc.get('current_innings', 1))
    innings = sc.setdefault('innings', {}).get(current_key)
    if not innings:
        raise ValueError('Start the innings before recording balls.')
    if innings.get('completed'):
        raise ValueError('This innings has already ended.')

    striker = _read_ref(innings, 'striker')
    current_bowler = _read_ref(innings, 'bowler')
    submitted_batsman = _ref(batsman_id, batsman)
    submitted_bowler = _ref(bowler_id, bowler)

    if innings.get('awaiting_bowler'):
        if not _has_player(submitted_bowler):
            raise ValueError('Select a new bowler for the next over.')
        previous = _read_ref(innings, 'previous_bowler')
        if _same_player(submitted_bowler, previous) or _same_player(submitted_bowler, current_bowler):
            raise ValueError('The previous bowler cannot bowl consecutive overs.')
        _write_ref(innings, 'previous_bowler', current_bowler)
        _write_ref(innings, 'bowler', submitted_bowler)
        innings['awaiting_bowler'] = False
        current_bowler = submitted_bowler
    elif _has_player(submitted_bowler) and not _same_player(submitted_bowler, current_bowler):
        raise ValueError('Bowler can only be changed after six legal balls.')

    if _has_player(submitted_batsman) and not _same_player(submitted_batsman, striker):
        raise ValueError('The submitted striker does not match the current striker.')

    out_ref = _ref(out_batsman_id, out_batsman)
    incoming_ref = _ref(new_batsman_id, new_batsman)
    if event == WICKET_EVENT:
        if not _has_player(out_ref):
            out_ref = striker
        if not wicket_type:
            raise ValueError('Select a wicket type.')
        if not _has_player(incoming_ref) and compute_innings_stats(innings)['wickets'] < MAX_WICKETS - 1:
            raise ValueError('Select the new batsman.')

    ball = build_ball(
        event,
        batsman=striker.get('name'),
        bowler=current_bowler.get('name'),
        out_batsman=out_ref.get('name') if event == WICKET_EVENT else None,
        wicket_type=wicket_type,
        new_batsman=incoming_ref.get('name') if event == WICKET_EVENT else None,
        batsman_id=striker.get('id'),
        bowler_id=current_bowler.get('id'),
        out_batsman_id=out_ref.get('id') if event == WICKET_EVENT else None,
        new_batsman_id=incoming_ref.get('id') if event == WICKET_EVENT else None,
    )
    innings.setdefault('history', []).append(ball)
    reconcile_innings(innings)
    stats = _complete_if_limit(sc, innings, current_key)

    if not innings.get('completed') and stats['legal_balls'] and stats['legal_balls'] % BALLS_PER_OVER == 0:
        _write_ref(innings, 'previous_bowler', current_bowler)
        innings['awaiting_bowler'] = True

    if current_key == '2' and sc.get('target') is not None and stats['runs'] >= sc['target']:
        innings['completed'] = True
        innings['awaiting_bowler'] = False

    match.scorecard = sc
    match.save(update_fields=['scorecard'])
    return summarize(match)


def edit_ball(
    match,
    index,
    event,
    *,
    out_batsman_id=None,
    out_batsman=None,
    wicket_type=None,
    new_batsman_id=None,
    new_batsman=None,
):
    sc = match.scorecard or {}
    innings = (sc.get('innings') or {}).get(str(sc.get('current_innings', 1)))
    if not innings:
        raise ValueError('No active innings to edit.')
    history = innings.get('history', [])
    if index is None or index < 0 or index >= len(history):
        raise ValueError('That ball does not exist in the current innings.')

    old = history[index]
    old_batter = _read_ref(old, 'batsman')
    old_bowler = _read_ref(old, 'bowler')

    incoming = _ref(new_batsman_id, new_batsman) if event == WICKET_EVENT else _ref()
    if event == WICKET_EVENT and not _has_player(incoming):
        incoming = _read_ref(old, 'new_batsman')

    out_ref = _ref(out_batsman_id, out_batsman) if event == WICKET_EVENT else _ref()
    if event == WICKET_EVENT and not _has_player(out_ref):
        out_ref = _read_ref(old, 'out_batsman')
        if not _has_player(out_ref):
            out_ref = old_batter

    history[index] = build_ball(
        event,
        batsman=old_batter.get('name'),
        bowler=old_bowler.get('name'),
        out_batsman=out_ref.get('name') if event == WICKET_EVENT else None,
        wicket_type=(wicket_type or old.get('wicket_type')) if event == WICKET_EVENT else None,
        new_batsman=incoming.get('name') if event == WICKET_EVENT else None,
        batsman_id=old_batter.get('id'),
        bowler_id=old_bowler.get('id'),
        out_batsman_id=out_ref.get('id') if event == WICKET_EVENT else None,
        new_batsman_id=incoming.get('id') if event == WICKET_EVENT else None,
    )

    innings['completed'] = False
    innings['awaiting_bowler'] = False
    if str(sc.get('current_innings', 1)) == '1':
        sc['target'] = None
    reconcile_innings(innings)
    _complete_if_limit(sc, innings, str(sc.get('current_innings', 1)))
    match.scorecard = sc
    match.save(update_fields=['scorecard'])
    return summarize(match)


def end_innings(match):
    sc = match.scorecard or {}
    key = str(sc.get('current_innings', 1))
    innings = (sc.get('innings') or {}).get(key)
    if not innings:
        raise ValueError('No active innings to end.')
    if innings.get('completed'):
        raise ValueError('This innings has already ended.')
    innings['completed'] = True
    innings['awaiting_bowler'] = False
    if key == '1':
        sc['target'] = compute_innings_stats(innings)['runs'] + 1
    match.scorecard = sc
    match.save(update_fields=['scorecard'])
    return summarize(match)


def undo_last_ball(match):
    sc = match.scorecard or {}
    key = str(sc.get('current_innings', 1))
    innings = (sc.get('innings') or {}).get(key)
    if not innings or not innings.get('history'):
        raise ValueError('No ball to undo.')
    innings['history'].pop()
    innings['completed'] = False
    innings['awaiting_bowler'] = False
    reconcile_innings(innings)
    if key == '1':
        sc['target'] = None
    match.scorecard = sc
    match.save(update_fields=['scorecard'])
    return summarize(match)


TOSS_BAT = 'bat'
TOSS_BOWL = 'bowl'
TOSS_DECISIONS = (TOSS_BAT, TOSS_BOWL)


def resolve_toss(team_a_id, team_b_id, winner_team_id, decision):
    """Who bats first, given the toss. Returns (batting_team_id, bowling_team_id).

    The toss winner chooses to bat or bowl: choosing "bat" means the winner
    bats first; choosing "bowl" means the *other* team bats first.
    """
    if winner_team_id not in (team_a_id, team_b_id):
        raise ValueError('The toss winner must be one of the two teams in this match.')
    if decision not in TOSS_DECISIONS:
        raise ValueError('The toss winner must choose to bat or to bowl.')
    other = team_b_id if winner_team_id == team_a_id else team_a_id
    return (winner_team_id, other) if decision == TOSS_BAT else (other, winner_team_id)


def toss_text(match, toss=None):
    """"Team A won the toss and elected to bat" — or None if no toss was recorded."""
    toss = toss if toss is not None else (match.scorecard or {}).get('toss')
    if not toss:
        return None
    winner = match.team_a if toss.get('winner_team') == match.team_a_id else match.team_b
    verb = 'bat' if toss.get('decision') == TOSS_BAT else 'bowl'
    return f'{winner.name} won the toss and elected to {verb}'


def init_scorecard(
    match,
    batting_team_id,
    bowling_team_id,
    striker_id,
    striker,
    non_striker_id,
    non_striker,
    bowler_id,
    bowler,
    max_overs,
    tournament_level,
    toss_winner_team=None,
    toss_decision=None,
):
    match.scorecard = {
        'toss': {
            'winner_team': toss_winner_team,
            'decision': toss_decision,
            'batting_first_team': batting_team_id,
        } if toss_winner_team is not None else None,
        'current_innings': 1,
        'target': None,
        'winner_team': None,
        'result_text': None,
        'max_overs': max_overs,
        'tournament_level': tournament_level,
        'innings': {
            '1': {
                'batting_team': batting_team_id,
                'bowling_team': bowling_team_id,
                'opening_striker_id': _clean_id(striker_id),
                'opening_striker': striker,
                'opening_non_striker_id': _clean_id(non_striker_id),
                'opening_non_striker': non_striker,
                'opening_bowler_id': _clean_id(bowler_id),
                'opening_bowler': bowler,
                'striker_id': _clean_id(striker_id),
                'striker': striker,
                'non_striker_id': _clean_id(non_striker_id),
                'non_striker': non_striker,
                'bowler_id': _clean_id(bowler_id),
                'bowler': bowler,
                'previous_bowler_id': None,
                'previous_bowler': None,
                'awaiting_bowler': False,
                'completed': False,
                'history': [],
            }
        },
    }
    match.save(update_fields=['scorecard'])
    return summarize(match)


def start_next_innings(match, striker_id, striker, non_striker_id, non_striker, bowler_id, bowler):
    sc = match.scorecard or {}
    innings = sc.get('innings') or {}
    if '2' in innings:
        raise ValueError('The second innings has already started.')
    first = innings.get('1')
    if not first:
        raise ValueError('Start the first innings before starting the second.')
    if not first.get('completed'):
        raise ValueError('End the 1st innings before starting the 2nd innings.')
    if sc.get('target') is None:
        sc['target'] = compute_innings_stats(first)['runs'] + 1

    sc['current_innings'] = 2
    innings['2'] = {
        'batting_team': first['bowling_team'],
        'bowling_team': first['batting_team'],
        'opening_striker_id': _clean_id(striker_id),
        'opening_striker': striker,
        'opening_non_striker_id': _clean_id(non_striker_id),
        'opening_non_striker': non_striker,
        'opening_bowler_id': _clean_id(bowler_id),
        'opening_bowler': bowler,
        'striker_id': _clean_id(striker_id),
        'striker': striker,
        'non_striker_id': _clean_id(non_striker_id),
        'non_striker': non_striker,
        'bowler_id': _clean_id(bowler_id),
        'bowler': bowler,
        'previous_bowler_id': None,
        'previous_bowler': None,
        'awaiting_bowler': False,
        'completed': False,
        'history': [],
    }
    sc['innings'] = innings
    match.scorecard = sc
    match.save(update_fields=['scorecard'])
    return summarize(match)


def finalize_result(match):
    sc = match.scorecard or {}
    innings = sc.get('innings') or {}
    if '1' not in innings:
        return None, None

    first_stats = compute_innings_stats(innings['1'])
    first_team = innings['1']['batting_team']
    if first_team == match.team_a_id:
        match.team_a_score = first_stats['runs']
    elif first_team == match.team_b_id:
        match.team_b_score = first_stats['runs']

    if '2' not in innings:
        return None, None

    second_stats = compute_innings_stats(innings['2'])
    second_team = innings['2']['batting_team']
    if second_team == match.team_a_id:
        match.team_a_score = second_stats['runs']
    elif second_team == match.team_b_id:
        match.team_b_score = second_stats['runs']

    target = sc.get('target') or first_stats['runs'] + 1
    if second_stats['runs'] >= target:
        winner = second_team
        wickets_left = MAX_WICKETS - second_stats['wickets']
        text = f'Won by {wickets_left} wicket{"s" if wickets_left != 1 else ""}'
    elif second_stats['runs'] == target - 1:
        winner = None
        text = 'Match tied'
    else:
        winner = first_team
        margin = first_stats['runs'] - second_stats['runs']
        text = f'Won by {margin} run{"s" if margin != 1 else ""}'

    sc['winner_team'] = winner
    sc['result_text'] = text
    match.scorecard = sc
    return winner, text
