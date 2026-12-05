"""Consistency check of the four-level cricket championship data (read-only).

Every team must be linked to its tournaments, matches and qualification history so that "View Team History"
can build the complete journey.  Used by the seed command (runs it at the end) and by `verify_cricket_data`.
"""
from django.urls import Resolver404, resolve

from . import ladder, level_tournaments, team_history
from .models import LadderEntry, Match, Team, TournamentQualification, TournamentSeries

LEVELS = ('village', 'taluk', 'revenue_division', 'district')


def verify(event_id=None, description=None):
    """Returns ``(issues, stats)``; `issues` is empty when everything is connected correctly."""
    series_qs = TournamentSeries.objects.filter(ladder_enabled=True, hierarchy_level__in=LEVELS)
    if event_id:
        series_qs = series_qs.filter(event_id=event_id)
    if description:
        series_qs = series_qs.filter(description=description)
    series = list(series_qs.select_related('next_series'))
    ids = {s.id for s in series}
    issues = []

    # 1. the level chain
    for s in series:
        if s.hierarchy_level != 'district' and s.finalized_at and (s.next_series_id is None or s.next_series_id not in ids):
            issues.append(f'{s.name}: not linked to a next-level tournament')
        elif s.next_series_id and s.next_series_id in ids and LEVELS.index(s.next_series.hierarchy_level) != LEVELS.index(s.hierarchy_level) + 1:
            issues.append(f'{s.name}: next level is {s.next_series.hierarchy_level}, expected the following level')

    # 2. entries, matches
    entries = list(LadderEntry.objects.filter(series__in=ids).select_related(
        'team', 'series', 'village__taluk__revenue_division', 'series__taluk', 'series__revenue_division', 'series__district'))
    for e in entries:       # a team plays only in the tournaments of ITS OWN taluk / revenue division / district
        if not level_tournaments.covers(e.series, e.village):
            issues.append(f'{e.team.name} ({e.village.name}, {e.village.taluk.name} Taluk) is outside {e.series.name}')
        if ladder.team_village(e.team) != e.village:
            issues.append(f'{e.team.name}: its entry in {e.series.name} uses a different village than the team')
    entry_keys = {(e.series_id, e.team_id) for e in entries}
    team_ids = {e.team_id for e in entries}
    matches = list(Match.objects.filter(series__in=ids).select_related('series'))
    for m in matches:
        for tid in (m.team_a_id, m.team_b_id):
            if (m.series_id, tid) not in entry_keys:
                issues.append(f'match {m.id}: team {tid} has no entry in {m.series.name}')
        if m.status == Match.STATUS_COMPLETED and not (m.scorecard or {}).get('innings'):
            issues.append(f'match {m.id}: completed without a scorecard')
    for e in entries:
        played = sum(1 for m in matches if m.series_id == e.series_id and m.status == Match.STATUS_COMPLETED
                     and e.team_id in (m.team_a_id, m.team_b_id))
        if played != e.played:
            issues.append(f'{e.team.name}: standings say {e.played} played, matches say {played}')

    # 3. qualification history
    quals = list(TournamentQualification.objects.filter(source_series__in=ids).select_related('source_series', 'target_series'))
    for q in quals:
        if (q.source_series_id, q.team_id) not in entry_keys:
            issues.append(f'qualification {q.id}: team {q.team_id} never played {q.source_series.name}')
        if (q.target_series_id, q.team_id) not in entry_keys:
            issues.append(f'qualification {q.id}: team {q.team_id} has no entry in {q.target_series.name}')
        if q.source_series.next_series_id != q.target_series_id:
            issues.append(f'qualification {q.id}: {q.source_series.name} does not lead to {q.target_series.name}')
    # (a team that enters a higher level without a qualification record is allowed: it is shown as "Direct Entry")

    # 3b. closed level tournaments sent exactly their Top 4 (the District winner is the champion)
    for s in series:
        if s.finalized_at and s.hierarchy_level != 'district':
            quota = min(s.qualification_count or 4, sum(1 for e in entries if e.series_id == s.id))
            sent = sum(1 for q in quals if q.source_series_id == s.id)
            if sent != quota:
                issues.append(f'{s.name}: closed but {sent} team(s) qualified instead of the Top {quota}')

    # 4. every team's history opens
    try:
        resolve('/api/events/teams/1/history/')
    except Resolver404:
        issues.append('the API route /api/events/teams/<id>/history/ is not installed (events/urls.py)')
    built = 0
    for team in Team.objects.filter(id__in=team_ids).select_related(
            'team_leader__area__village__taluk__revenue_division__district'):
        try:
            h = team_history.team_history(team)
        except Exception as exc:   # noqa: BLE001 - report, never hide
            issues.append(f'{team.name} (id {team.id}): history failed - {exc!r}')
            continue
        built += 1
        reached = [j for j in h['journey'] if j['reached']]
        if not reached:
            issues.append(f'{team.name} (id {team.id}): history shows no level')
        if h['summary']['played'] != sum(j['played'] for j in reached) + len(h['other_matches']):
            issues.append(f'{team.name} (id {team.id}): journey matches do not add up to the total')
    stats = {'series': len(series), 'teams': len(team_ids), 'entries': len(entries), 'matches': len(matches),
             'qualifications': len(quals), 'histories_built': built}
    return issues, stats
