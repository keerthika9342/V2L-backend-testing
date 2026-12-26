"""The district hierarchy and the qualification flow, with the live state of every tournament (nothing stored).

    District -> Revenue Divisions -> Taluks -> Villages        (geography)
    Village Level -> Taluk Level -> Revenue Division Level -> District Level   (cumulative points-based promotion)
"""
from .level_tournaments import district_of
from geo.models import District, Village

from . import ladder
from .models import LadderEntry, Match, TournamentQualification, TournamentSeries

FLOW = [
    {'level': 'village', 'label': 'Village Level', 'held_over': 'taluk',
     'rule': 'All village teams of one taluk play each other in that taluk\'s Village Level tournament.',
     'qualifies': '10 cumulative points qualify for the Taluk Level'},
    {'level': 'taluk', 'label': 'Taluk Level', 'held_over': 'taluk',
     'rule': 'Village teams that reach 10 points enter the Taluk Level.',
     'qualifies': '20 cumulative points qualify for the Revenue Division Level'},
    {'level': 'revenue_division', 'label': 'Revenue Division Level', 'held_over': 'revenue division',
     'rule': 'Taluk teams that reach 20 points enter the Revenue Division Level.',
     'qualifies': '30 cumulative points qualify for the District Level'},
    {'level': 'district', 'label': 'District Level', 'held_over': 'district',
     'rule': 'Teams reaching 30 points play for the district title.',
     'qualifies': 'Winner is the District Champion'},
]


def _summary(series, matches):
    if series is None:
        return None
    ranked = ladder.rank_entries(list(ladder.active_entries(series)))
    played = sum(1 for m in matches.get(series.id, []) if m == Match.STATUS_COMPLETED)
    total = len(matches.get(series.id, []))
    closed = bool(series.finalized_at)
    last = series.hierarchy_level == 'district'
    quota = 1 if last else 0
    qualified = ([{'team': ranked[0].team_id, 'team_name': ranked[0].team.name, 'rank': 1}]
                 if last and closed and ranked else [])
    if not last:
        qualified = [{'team': q.team_id, 'team_name': q.team.name, 'rank': q.source_rank}
                     for q in series.qualifications_out.select_related('team').order_by('qualified_at', 'id')]
    if not closed:
        status, status_display = ('running', 'In progress') if played else ('not_started', 'Not started')
    else:
        status, status_display = 'closed', 'District Champion crowned' if last else 'Closed - points-qualified teams promoted'
    return {'id': series.id, 'name': series.name, 'level': series.hierarchy_level, 'teams': ladder._entries(series).count(), 'active_teams': len(ranked), 'target_points': ladder.AREA_PROMOTION_TARGETS.get(series.hierarchy_level),
            'matches_played': played, 'matches_total': total, 'closed': closed, 'status': status,
            'status_display': status_display, 'qualification_count': quota,
            'leader': {'team': ranked[0].team_id, 'team_name': ranked[0].team.name, 'points': ranked[0].points} if ranked else None,
            'qualified': qualified,
            'next_series': series.next_series_id, 'next_series_name': series.next_series.name if series.next_series_id else None}


def structure(event_id=None, district_id=None):
    qs = TournamentSeries.objects.filter(ladder_enabled=True, hierarchy_level__in=[f['level'] for f in FLOW])
    if event_id:
        qs = qs.filter(event_id=event_id)
    series = list(qs.select_related('next_series', 'district', 'taluk__revenue_division__district',
                                    'revenue_division__district', 'village__taluk__revenue_division__district'))
    if district_id is not None:
        district = District.objects.get(pk=district_id)
    else:
        final = next((s for s in series if s.hierarchy_level == 'district' and s.district_id), None)
        district = final.district if final else next((d for s in series if (d := district_of(s))), None)
        if district is None:
            district = District.objects.filter(is_active=True).first()
    series = [s for s in series if district and district_of(s) == district]
    district_series = next((s for s in series if s.hierarchy_level == 'district'), None)
    matches = {}
    for sid, status in Match.objects.filter(series__in=[s.id for s in series]).values_list('series_id', 'status'):
        matches.setdefault(sid, []).append(status)

    def pick(level, field, obj_id):
        return next((s for s in series if s.hierarchy_level == level and getattr(s, field + '_id') == obj_id), None)

    summ = lambda s: _summary(s, matches)
    divisions = []
    in_district = set()
    for s in series:
        div = s.revenue_division if s.revenue_division_id else (s.taluk.revenue_division if s.taluk_id else None)
        if div and district and div.district_id == district.id:
            in_district.add(div.id)
    for div in (district.revenue_divisions.filter(is_active=True).order_by('name') if district else []):
        if div.id not in in_district:
            continue
        taluks = []
        for t in div.taluks.filter(is_active=True).order_by('name'):
            if not (pick('village', 'taluk', t.id) or pick('taluk', 'taluk', t.id)):
                continue
            taluks.append({'id': t.id, 'name': t.name, 'villages': Village.objects.filter(taluk=t, is_active=True).count(),
                           'village_level': summ(pick('village', 'taluk', t.id)), 'taluk_level': summ(pick('taluk', 'taluk', t.id))})
        divisions.append({'id': div.id, 'name': div.name, 'taluk_count': len(taluks),
                          'villages': sum(t['villages'] for t in taluks), 'taluks': taluks,
                          'level': summ(pick('revenue_division', 'revenue_division', div.id))})
    champion = None
    dsum = summ(district_series)
    if dsum and dsum['closed'] and dsum['qualified']:
        champion = dsum['qualified'][0]
    return {'district': {'id': district.id, 'name': district.name} if district else None,
            'flow': FLOW, 'top_n': 4,
            'totals': {'revenue_divisions': len(divisions), 'taluks': sum(d['taluk_count'] for d in divisions),
                       'villages': sum(d['villages'] for d in divisions)},
            'divisions': divisions, 'district_level': dsum, 'champion': champion}
