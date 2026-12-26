"""Place-wise views of the cricket ladder.

* ``area_payload``   - user side: the road-map of ONE team (Village -> ... -> Tamil Nadu)
  and the teams + players inside the area the team has reached.
* ``places_payload`` - admin side: the full Zone > District > Revenue Division > Taluk >
  Village tree with team/player counts, plus a flat, filterable player table.

Visibility rule (user side): a team only sees the area of its CURRENT level.
A village-level team sees its own village; once it reaches Taluk it sees every
village of its taluk; Revenue Division -> every taluk of its division; District
-> the whole district; Zone -> every district of its zone; State -> Tamil Nadu.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from typing import Optional

from django.db.models import Q

from geo.models import District, RevenueDivision, Taluk, Village

from . import ladder
from .models import Team, TeamMember

LEVELS = ladder.LEVELS


def _players_by_team(team_ids):
    """``{team_id: [member dict]}`` - accepted members only, no contact details."""
    out = defaultdict(list)
    qs = (TeamMember.objects.filter(team_id__in=team_ids, status=TeamMember.STATUS_ACCEPTED)
          .select_related('user').order_by('team_id', 'joined_at'))
    for m in qs:
        out[m.team_id].append({
            'id': m.user_id, 'name': m.user.full_name, 'role': m.member_type,
            'role_display': m.get_member_type_display(), 'position': m.position,
            'number': m.player_number, 'is_leader': False,
        })
    return out


def _scope_q(level: str, village, zmap: dict) -> Q:
    """Entries whose village lies inside the area of `level` that contains `village`."""
    taluk = village.taluk
    division = taluk.revenue_division
    district = division.district
    if level == 'village':
        return Q(village=village)
    if level == 'taluk':
        return Q(village__taluk=taluk)
    if level == 'revenue_division':
        return Q(village__taluk__revenue_division=division)
    if level == 'district':
        return Q(village__taluk__revenue_division__district=district)
    if level == 'zone':
        zone = zmap.get(district.id)
        if zone is None:
            return Q(village__taluk__revenue_division__district=district)
        ids = [d for d, z in zmap.items() if z[0] == zone[0]]
        return Q(village__taluk__revenue_division__district_id__in=ids)
    return Q()  # state: everything


def _team_card(entry, rank, players):
    village = entry.village
    taluk = village.taluk
    return {
        'team': entry.team_id, 'team_name': entry.team.name, 'leader': entry.team.team_leader.full_name,
        'level': entry.level, 'level_display': ladder.level_label(entry.level),
        'points': entry.points, 'played': entry.played, 'won': entry.won, 'rank': rank,
        'village': village.name, 'taluk': taluk.name,
        'revenue_division': taluk.revenue_division.name, 'district': taluk.revenue_division.district.name,
        'players_count': len(players), 'players': players,
    }


# ──────────────────────────────────────────────────────────────────────────
# User side
# ──────────────────────────────────────────────────────────────────────────

def area_payload(series, team: Team) -> Optional[dict]:
    entry = ladder._entries(series, team=team).first()
    if entry is None:
        return None
    zmap, targets = ladder.zone_map(), ladder.targets_for(series)
    village = entry.village
    taluk = village.taluk
    division = taluk.revenue_division
    district = division.district
    is_area = bool(series.hierarchy_level)
    levels = ladder.AREA_LEVELS if is_area else LEVELS
    current_index = levels.index(entry.level) if entry.level in levels else 0

    all_entries = list(ladder.active_entries(series))

    def inside(level):
        if is_area:
            return all_entries
        q_loc = ladder.location_of(village, level, zmap)
        if q_loc is None:
            return []
        return [e for e in all_entries if ladder.location_of(e.village, level, zmap) == q_loc]

    roadmap = []
    for index, level in enumerate(levels):
        loc = ladder.location_of(village, level, zmap)
        roadmap.append({
            'level': level, 'label': ladder.level_label(level),
            'name': loc[1] if loc else 'Zone not assigned yet',
            'target_points': targets[level],
            'status': 'done' if index < current_index else 'current' if index == current_index else 'locked',
            'teams': len(inside(level)) if index <= current_index else None,
        })

    my_loc = ladder.loc_in(series, village, entry.level, zmap)
    scope = all_entries if is_area else [e for e in all_entries if ladder.location_of(e.village, entry.level, zmap) == my_loc]
    pool = ladder.pool_of(entry, zmap)
    rank_of = {e.id: i for i, e in enumerate(pool, start=1)}

    # Small areas (village / taluk / division) list every team and player.  Big areas (district, zone,
    # Tamil Nadu) would be thousands of rows, so they show a per-area summary plus the full detail of the
    # teams the user actually plays against: their own pool.
    big = entry.level in ('district', 'zone', 'state') and not is_area
    detail = pool if big else scope
    team_ids = [e.team_id for e in detail]
    players = _players_by_team(team_ids)
    leaders = {e.team_id: e.team.team_leader_id for e in detail}
    for tid, plist in players.items():
        for p in plist:
            p['is_leader'] = p['id'] == leaders.get(tid)

    summary = []
    if big:
        def child_name(e):
            v = e.village
            if entry.level == 'district':
                return v.taluk.name
            d = v.taluk.revenue_division.district
            if entry.level == 'zone':
                return d.name
            z = zmap.get(d.id)
            return z[1] if z else 'Zone not assigned'
        counts = {}
        for e in scope:
            counts[child_name(e)] = counts.get(child_name(e), 0) + 1
        label = {'district': 'Taluk', 'zone': 'District', 'state': 'Zone'}[entry.level]
        summary = [{'name': n, 'teams': c, 'label': label} for n, c in sorted(counts.items())]

    by_village = OrderedDict()
    for e in sorted(detail, key=lambda x: (x.village.taluk.name, x.village.name, -x.points)):
        key = (e.village.taluk.name, e.village.name)
        by_village.setdefault(key, []).append(_team_card(e, rank_of.get(e.id), players.get(e.team_id, [])))

    players_in_area = 0
    scope_ids = [e.team_id for e in scope]
    for i in range(0, len(scope_ids), 500):
        players_in_area += TeamMember.objects.filter(
            team_id__in=scope_ids[i:i + 500], status=TeamMember.STATUS_ACCEPTED).count()

    loc = my_loc
    return {
        'team': team.id, 'level': entry.level, 'level_display': ladder.level_label(entry.level),
        'area_name': loc[1] if loc else None,
        'home': {'village': village.name, 'taluk': taluk.name, 'revenue_division': division.name,
                 'district': district.name, 'zone': (zmap.get(district.id) or (None, None))[1]},
        'roadmap': roadmap,
        'teams_in_area': len(scope), 'players_in_area': players_in_area,
        'detail_scope': 'your pool' if big else 'whole area', 'summary': summary,
        'villages': [{'taluk': t, 'village': v, 'teams': cards} for (t, v), cards in by_village.items()],
    }


# ──────────────────────────────────────────────────────────────────────────
# Admin side
# ──────────────────────────────────────────────────────────────────────────

def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def places_payload(series, params) -> dict:
    zmap = ladder.zone_map()
    entries = list(ladder._entries(series))
    players = _players_by_team([e.team_id for e in entries])
    leaders = {e.team_id: e.team.team_leader_id for e in entries}

    def zone_name(entry):
        z = zmap.get(entry.village.taluk.revenue_division.district_id)
        return (z[0], z[1]) if z else (0, 'Zone not assigned')

    # ---------- tree: EVERY Tamil Nadu place, teams or not ----------
    team_by_village, player_by_village = defaultdict(int), defaultdict(int)
    for e in entries:
        team_by_village[e.village_id] += 1
        player_by_village[e.village_id] += len(players.get(e.team_id, []))

    def make(level, pk, name, children):
        return {'id': pk, 'name': name, 'level': level, 'children': children,
                'villages': sum(c['villages'] for c in children) if level != 'village' else 1,
                'teams': sum(c['teams'] for c in children) if level != 'village' else team_by_village.get(pk, 0),
                'players': sum(c['players'] for c in children) if level != 'village' else player_by_village.get(pk, 0)}

    villages_by_taluk = defaultdict(list)
    for pk, name, taluk_id in Village.objects.order_by('name').values_list('id', 'name', 'taluk_id'):
        villages_by_taluk[taluk_id].append(make('village', pk, name, []))
    taluks_by_division = defaultdict(list)
    for pk, name, division_id in Taluk.objects.order_by('name').values_list('id', 'name', 'revenue_division_id'):
        taluks_by_division[division_id].append(make('taluk', pk, name, villages_by_taluk.get(pk, [])))
    divisions_by_district = defaultdict(list)
    for pk, name, district_id in RevenueDivision.objects.order_by('name').values_list('id', 'name', 'district_id'):
        divisions_by_district[district_id].append(make('revenue_division', pk, name, taluks_by_division.get(pk, [])))
    districts_by_zone = defaultdict(list)
    for pk, name in District.objects.filter(state__name__iexact='Tamil Nadu').order_by('name').values_list('id', 'name'):
        zone_id, zone_label = zmap.get(pk, (0, 'Zone not assigned'))
        districts_by_zone[(zone_id, zone_label)].append(make('district', pk, name, divisions_by_district.get(pk, [])))
    tree = [make('zone', zid, zname, districts)
            for (zid, zname), districts in sorted(districts_by_zone.items(), key=lambda kv: (kv[0][0] == 0, kv[0][1]))]
    place_totals = {
        'zones': len(tree), 'districts': sum(len(z['children']) for z in tree),
        'revenue_divisions': sum(len(d['children']) for z in tree for d in z['children']),
        'taluks': sum(len(r['children']) for z in tree for d in z['children'] for r in d['children']),
        'villages': sum(z['villages'] for z in tree),
    }

    # ---------- flat player table ----------
    f = {k: _int(params.get(k)) for k in ('zone', 'district', 'revenue_division', 'taluk', 'village', 'team')}
    level = params.get('level') or None
    q = (params.get('q') or '').strip().lower()
    rows = []
    teams_shown = 0
    for e in sorted(entries, key=lambda x: (x.village.taluk.revenue_division.district.name, x.village.taluk.name,
                                           x.village.name, -x.points)):
        v = e.village
        t = v.taluk
        dv = t.revenue_division
        d = dv.district
        zid, zname = zone_name(e)
        if f['zone'] is not None and f['zone'] != zid:
            continue
        if f['district'] is not None and f['district'] != d.id:
            continue
        if f['revenue_division'] is not None and f['revenue_division'] != dv.id:
            continue
        if f['taluk'] is not None and f['taluk'] != t.id:
            continue
        if f['village'] is not None and f['village'] != v.id:
            continue
        if f['team'] is not None and f['team'] != e.team_id:
            continue
        if level and level != e.level:
            continue
        team_rows = []
        for p in players.get(e.team_id, []):
            if q and q not in p['name'].lower() and q not in e.team.name.lower():
                continue
            team_rows.append({
                'player_id': p['id'], 'player': p['name'], 'role': p['role_display'], 'position': p['position'],
                'is_leader': p['id'] == leaders.get(e.team_id),
                'team': e.team_id, 'team_name': e.team.name,
                'level': e.level, 'level_display': ladder.level_label(e.level), 'points': e.points,
                'village': v.name, 'taluk': t.name, 'revenue_division': dv.name, 'district': d.name, 'zone': zname,
            })
        if team_rows:
            teams_shown += 1
            rows.extend(team_rows)

    limit = min(_int(params.get('limit')) or 1000, 5000)
    offset = _int(params.get('offset')) or 0
    return {
        'series': series.id,
        'totals': {**place_totals, 'teams': len(entries), 'players': sum(len(v) for v in players.values()),
                   'teams_shown': teams_shown, 'players_shown': len(rows)},
        'tree': tree,
        'count': len(rows),
        'rows': rows[offset:offset + limit],
    }
