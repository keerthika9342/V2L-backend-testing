"""A team's complete history, from the real LadderEntry / Match / scorecard rows (nothing stored, always current)."""
from django.db.models import Q

from . import cricket, ladder, player_stats
from .models import LadderEntry, Match, Team, TeamMember, TournamentQualification, TournamentTeamRegistration

LEVELS = player_stats.LEVELS
LEVEL_LABELS = player_stats.LEVEL_LABELS


def _pct(part, whole):
    return round(part / whole * 100, 1) if whole else 0.0


def _level_of(match):
    """The ladder level a match belongs to, or None (a challenge / friendly match with no level tournament)."""
    series = match.series
    return series.hierarchy_level if series is not None and series.hierarchy_level in LEVELS else None


def _own_and_opp(match, team_id):
    if match.team_a_id == team_id:
        return match.team_a_score, match.team_b_score, match.team_b
    return match.team_b_score, match.team_a_score, match.team_a


def _record(matches, team_id):
    """Totals over completed matches: played / won / lost / tied, runs for and against, highest and lowest score."""
    won = lost = tied = 0
    runs = conceded = scored_matches = 0
    highest = lowest = None
    for m in matches:
        own, opp, opponent = _own_and_opp(m, team_id)
        winner = player_stats.match_winner(m)
        if winner == team_id:
            won += 1
        elif winner is None:
            tied += 1
        else:
            lost += 1
        if own is None:
            continue
        scored_matches += 1
        runs += own
        conceded += opp or 0
        entry = {'score': own, 'against': opponent.name, 'match': m.id, 'date': m.date.isoformat(),
                 'level': _level_of(m)}
        if highest is None or own > highest['score']:
            highest = entry
        if lowest is None or own < lowest['score']:
            lowest = entry
    played = len(matches)
    return {'played': played, 'won': won, 'lost': lost, 'tied': tied, 'win_percentage': _pct(won, played),
            'total_runs': runs, 'runs_conceded': conceded,
            'average_score': round(runs / scored_matches, 1) if scored_matches else 0.0,
            'average_conceded': round(conceded / scored_matches, 1) if scored_matches else 0.0,
            'highest_score': highest, 'lowest_score': lowest}


def _match_row(m, team_id):
    own, opp, opponent = _own_and_opp(m, team_id)
    winner = player_stats.match_winner(m)
    level = _level_of(m)
    return {'match': m.id, 'date': m.date.isoformat(), 'series': m.series_id,
            'series_name': m.series.name if m.series_id else None,
            'level': level, 'level_display': LEVEL_LABELS.get(level) if level else None,
            'opponent_id': opponent.id, 'opponent': opponent.name, 'own_score': own, 'opponent_score': opp,
            'result': 'won' if winner == team_id else ('tied' if winner is None else 'lost'),
            'result_text': (m.scorecard or {}).get('result_text')}


def _best_performances(matches, team_id):
    """Best team and individual performances, read from the real scorecards (an unreadable scorecard is skipped)."""
    best_bat = best_bowl = biggest_win = None
    for m in matches:
        own, opp, opponent = _own_and_opp(m, team_id)
        if own is not None and opp is not None and player_stats.match_winner(m) == team_id and own > opp:
            if biggest_win is None or own - opp > biggest_win['margin']:
                biggest_win = {'margin': own - opp, 'score': own, 'against_score': opp, 'against': opponent.name,
                               'match': m.id, 'date': m.date.isoformat(), 'result_text': (m.scorecard or {}).get('result_text')}
        try:
            innings = ((m.scorecard or {}).get('innings') or {}).values()
            for inn in innings:
                stats = cricket.compute_innings_stats(inn)
                if inn.get('batting_team') == team_id:
                    for row in stats['batter_stats']:
                        if best_bat is None or (row['runs'], -row['balls']) > (best_bat['runs'], -best_bat['balls']):
                            best_bat = {'name': row['name'], 'runs': row['runs'], 'balls': row['balls'], 'not_out': not row['out'],
                                        'against': opponent.name, 'match': m.id, 'date': m.date.isoformat()}
                elif inn.get('bowling_team') == team_id:
                    for row in stats['bowler_stats']:
                        if not row['balls']:
                            continue
                        if best_bowl is None or (row['wickets'], -row['runs']) > (best_bowl['wickets'], -best_bowl['runs']):
                            best_bowl = {'name': row['name'], 'wickets': row['wickets'], 'runs': row['runs'],
                                         'against': opponent.name, 'match': m.id, 'date': m.date.isoformat()}
        except Exception:   # a damaged / legacy scorecard must never break the page
            continue
    if best_bat and not best_bat['runs']:
        best_bat = None
    if best_bowl and not best_bowl['wickets']:
        best_bowl = None
    return {'biggest_win': biggest_win, 'best_batting': best_bat, 'best_bowling': best_bowl}


def _journey(team, matches):
    """One stage for each of the four levels, built from the real LadderEntry / TournamentQualification /
    TournamentTeamRegistration rows.  A level the team never played is reported as not reached - never invented."""
    entries = {}
    for entry in (LadderEntry.objects.filter(team=team, series__hierarchy_level__in=LEVELS)
                  .select_related('series', 'series__next_series').order_by('joined_at', 'id')):
        entries[entry.series.hierarchy_level] = entry          # one entry per level (the latest, if ever more than one)
    quals = list(TournamentQualification.objects.filter(team=team)
                 .select_related('source_series', 'target_series').order_by('qualified_at', 'id'))
    came_from = {q.target_series_id: q for q in quals}
    went_to = {q.source_series_id: q for q in quals}
    regs = {r.series_id: r for r in TournamentTeamRegistration.objects.filter(team=team).select_related('series')}
    by_series = {}
    for m in matches:
        if m.series_id:
            by_series.setdefault(m.series_id, []).append(m)

    reached_idx = [LEVELS.index(lv) for lv in LEVELS if lv in entries]
    start_idx = min(reached_idx) if reached_idx else None
    stages = []
    for idx, lv in enumerate(LEVELS):
        base = {'level': lv, 'level_display': LEVEL_LABELS[lv], 'order': idx + 1}
        entry = entries.get(lv)
        if entry is None:
            note = (f'Entered directly at {LEVEL_LABELS[LEVELS[start_idx]]}, so this level was not played'
                    if start_idx is not None and idx < start_idx else 'Not reached yet')
            stages.append({**base, 'reached': False, 'status': 'not_reached', 'status_display': 'Not reached',
                           'note': note, 'entry_type': None, 'entry_display': None, 'is_start': False})
            continue
        series = entry.series
        ranked = ladder.rank_entries(list(ladder.active_entries(series)))
        rank = next((i for i, e in enumerate(ranked, start=1) if e.id == entry.id), None)
        last = lv == 'district'
        closed = bool(series.finalized_at)
        qual_out = went_to.get(series.id)
        if qual_out is not None:
            rank = qual_out.source_rank
        if closed and last and rank == 1:
            status, status_display = 'champion', 'District Champion'
        elif qual_out is not None:
            status = 'qualified'
            status_display = f'Qualified for {qual_out.target_series.name}'
        elif closed:
            status, status_display = 'finished', f'Finished #{rank}' if rank else 'Finished'
        else:
            status, status_display = 'running', 'In progress'
        qual_in = came_from.get(series.id)
        if qual_in is not None:
            src = qual_in.source_series
            entry_type, entry_display = 'qualified', f'Qualified from {LEVEL_LABELS.get(src.hierarchy_level, src.name)}'
            entered_from = {'series': src.id, 'series_name': src.name, 'level': src.hierarchy_level,
                            'level_display': LEVEL_LABELS.get(src.hierarchy_level), 'rank': qual_in.source_rank,
                            'qualified_at': qual_in.qualified_at.isoformat() if qual_in.qualified_at else None}
        else:
            entry_type, entry_display, entered_from = 'direct', 'Direct Entry', None
        reg = regs.get(series.id)
        mrows = [_match_row(m, team.id) for m in by_series.get(series.id, [])]
        rec = _record(by_series.get(series.id, []), team.id)
        stages.append({
            **base, 'reached': True, 'is_start': idx == start_idx, 'note': None,
            'series': series.id, 'series_name': series.name, 'rank': rank, 'teams': ladder._entries(series).count(),
            'closed': closed, 'status': status, 'status_display': status_display,
            'in_qualifying_position': bool(last and rank == 1 and not closed),
            'entry_type': entry_type, 'entry_display': entry_display, 'entered_from': entered_from,
            'registration': {'status': reg.status, 'submitted_at': reg.submitted_at.isoformat()} if reg else None,
            'qualified_to': ({'series': qual_out.target_series_id, 'series_name': qual_out.target_series.name,
                              'level': qual_out.target_series.hierarchy_level,
                              'level_display': LEVEL_LABELS.get(qual_out.target_series.hierarchy_level),
                              'rank': qual_out.source_rank,
                              'qualified_at': qual_out.qualified_at.isoformat() if qual_out.qualified_at else None}
                             if qual_out else None),
            'played': rec['played'], 'won': rec['won'], 'lost': rec['lost'], 'tied': rec['tied'], 'points': entry.points,
            'win_percentage': rec['win_percentage'], 'total_runs': rec['total_runs'], 'average_score': rec['average_score'],
            'highest_score': rec['highest_score'], 'matches': mrows,
            # kept for older clients
            'next_series': qual_out.target_series_id if qual_out else None,
            'next_series_name': qual_out.target_series.name if qual_out else None,
        })
    return stages


def _achievements(journey, overall, best):
    out = []
    played = [j for j in journey if j['reached']]
    for j in played:
        if j['status'] == 'champion':
            out.append({'icon': 'trophy', 'title': 'District Champion', 'detail': j['series_name']})
    if played:
        top = played[-1]
        out.append({'icon': 'level', 'title': f"Reached the {top['level_display']}", 'detail': top['series_name']})
    for j in played:
        if j['status'] == 'qualified':
            out.append({'icon': 'qualified', 'title': f"Qualified from the {j['level_display']}",
                        'detail': f"Reached {j['points']} points - moved on to {j['next_series_name']}"})
        if j['closed'] and j['rank'] == 1 and j['status'] != 'champion':
            out.append({'icon': 'first', 'title': f"Topped the {j['level_display']} table", 'detail': j['series_name']})
        if j['played'] >= 3 and j['lost'] == 0 and j['won'] == j['played']:
            out.append({'icon': 'unbeaten', 'title': f"Unbeaten in the {j['level_display']}",
                        'detail': f"{j['won']} wins from {j['played']} matches"})
    hs = overall['highest_score']
    if hs:
        out.append({'icon': 'bat', 'title': f"Highest team score: {hs['score']}", 'detail': f"vs {hs['against']}"})
    if best['biggest_win']:
        bw = best['biggest_win']
        out.append({'icon': 'win', 'title': f"Biggest win: by {bw['margin']} runs",
                    'detail': f"{bw['score']} vs {bw['against_score']} against {bw['against']}"})
    if overall['played'] and overall['won'] == overall['played']:
        out.append({'icon': 'unbeaten', 'title': 'Won every match played', 'detail': f"{overall['won']} from {overall['played']}"})
    return out


def team_history(team, recent=15):
    village = ladder.team_village(team)
    matches = list(Match.objects.filter(Q(team_a=team) | Q(team_b=team), status=Match.STATUS_COMPLETED)
                   .select_related('series', 'team_a', 'team_b').order_by('date', 'id'))
    overall = _record(matches, team.id)
    by_level = {}
    for lv in LEVELS:
        lm = [m for m in matches if _level_of(m) == lv]
        if lm:
            rec = _record(lm, team.id)
            rec['level_display'] = LEVEL_LABELS[lv]
            by_level[lv] = rec
    other = [m for m in matches if _level_of(m) is None]      # matches that belong to no level tournament
    journey = _journey(team, matches)
    best = _best_performances(matches, team.id)

    # Squad: every player's real tournament figures (from scorecards of the level tournaments).
    sc_matches = [m for m in matches if (m.scorecard or {}).get('innings') and _level_of(m)]
    try:
        totals = player_stats.aggregate(sc_matches)
    except Exception:
        totals = {}
    squad_rows = []
    members = list(TeamMember.objects.filter(team=team, member_type=TeamMember.TYPE_PLAYER,
                                             status=TeamMember.STATUS_ACCEPTED).select_related('user').order_by('id'))
    for m in members:
        fin = player_stats._finish(totals[m.id]) if m.id in totals else None
        squad_rows.append({'player_id': m.id, 'name': m.user.full_name, 'position': m.position or None,
                           'number': m.player_number or None, 'is_captain': m.user_id == team.team_leader_id,
                           'matches': fin['matches'] if fin else 0, 'runs': fin['runs'] if fin else 0,
                           'highest': fin['highest'] if fin else 0, 'strike_rate': fin['strike_rate'] if fin else 0.0,
                           'wickets': fin['wickets'] if fin else 0, 'economy': fin['economy'] if fin else None})
    top_scorer = max((r for r in squad_rows if r['runs']), key=lambda r: r['runs'], default=None)
    top_wickets = max((r for r in squad_rows if r['wickets']), key=lambda r: (r['wickets'], -(r['economy'] or 99)), default=None)

    recent_rows = [_match_row(m, team.id) for m in sorted(matches, key=lambda m: (m.date, m.id), reverse=True)[:recent]]
    played_stages = [j for j in journey if j['reached']]
    start = played_stages[0] if played_stages else None
    current = played_stages[-1] if played_stages else None
    champion = any(j['status'] == 'champion' for j in journey)
    leader = team.team_leader
    return {
        'team': {'id': team.id, 'name': team.name, 'description': team.description,
                 'captain': leader.full_name if leader else None, 'village': village.name if village else None,
                 'taluk': village.taluk.name if village else None,
                 'revenue_division': village.taluk.revenue_division.name if village else None,
                 'district': village.taluk.revenue_division.district.name if village else None,
                 'is_champion': champion, 'event': team.event_id},
        'path': {'started_level': start['level'] if start else None,
                 'started_level_display': start['level_display'] if start else None,
                 'entered_directly': bool(start and start['entry_type'] == 'direct'),
                 'entry_display': start['entry_display'] if start else None,
                 'current_level': current['level'] if current else None,
                 'current_level_display': current['level_display'] if current else None,
                 'current_status': current['status_display'] if current else None,
                 'levels_played': len(played_stages),
                 'direct_entries': sum(1 for j in played_stages if j['entry_type'] == 'direct'),
                 'qualifications': sum(1 for j in played_stages if j['entry_type'] == 'qualified')},
        'summary': overall, 'by_level': by_level, 'journey': journey, 'best': best,
        'other_matches': [_match_row(m, team.id) for m in other],
        'achievements': _achievements(journey, overall, best),
        'squad': squad_rows, 'top_scorer': top_scorer, 'top_wicket_taker': top_wickets,
        'recent_matches': recent_rows,
    }
