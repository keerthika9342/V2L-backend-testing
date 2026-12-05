"""Builders shared by the cricket-ladder tests and the demo / test seeder.

Nothing here is used by the running application — it only creates test data
(users, villages, teams, a cricket game + tournament) in the normal models.
"""
from __future__ import annotations

import datetime
import itertools
import re

from django.utils import timezone

from accounts.models import User
from geo.models import Area, Country, CricketZone, District, RevenueDivision, State, Taluk, Village

from . import ladder
from .models import Event, LadderEntry, Match, Team, TeamMember, TournamentSeries

PASSWORD = 'Test@1234'
_mobile = itertools.count(9100000000)


def slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '.', text.lower()).strip('.')


def next_mobile() -> str:
    while True:
        value = str(next(_mobile))
        if not User.objects.filter(mobile=value).exists():
            return value


def tamil_nadu() -> State:
    india, _ = Country.objects.get_or_create(name='India', defaults={'code': '91'})
    state, _ = State.objects.get_or_create(country=india, name='Tamil Nadu', defaults={'code': '33'})
    return state


def get_or_make_village(district_name, division_name, taluk_name, village_name) -> Village:
    """Create (or reuse) one District -> Revenue Division -> Taluk -> Village chain."""
    state = tamil_nadu()
    district = District.objects.filter(state=state, name__iexact=district_name).first()
    if district is None:
        district = District.objects.create(
            state=state, name=district_name, code=f'T{District.objects.filter(state=state).count() + 1:03d}')
    division, _ = RevenueDivision.objects.get_or_create(district=district, name=division_name)
    taluk, _ = Taluk.objects.get_or_create(revenue_division=division, name=taluk_name)
    village, _ = Village.objects.get_or_create(taluk=taluk, name=village_name, defaults={'code': f'TEST-{slug(village_name)}'[:30]})
    return village


def assign_zone(zone_name: str, *district_names: str) -> CricketZone:
    zone, _ = CricketZone.objects.get_or_create(name=zone_name)
    state = tamil_nadu()
    for name in district_names:
        district = District.objects.get(state=state, name__iexact=name)
        zone.districts.add(district)
    return zone


def make_admin(email='ladder.admin@test.com') -> User:
    user = User.objects.filter(email=email).first()
    if user:
        return user
    return User.objects.create_user(email=email, password=PASSWORD, full_name='Ladder Admin',
                                    mobile=next_mobile(), role=User.ADMIN)


def make_event(admin, name='Tamil Nadu Cricket') -> Event:
    event = Event.objects.filter(event_type__iexact='Cricket').first()
    if event:
        return event
    today = timezone.localdate()
    return Event.objects.create(
        name=name, event_type='Cricket', event_date=today, event_time=datetime.time(9, 0), venue='Village Ground',
        description='Village to Tamil Nadu cricket ladder', registration_start_date=today,
        registration_end_date=today + datetime.timedelta(days=365), max_teams=100000, created_by=admin)


def make_series(event, name='Tamil Nadu Cricket Championship', **kwargs) -> TournamentSeries:
    series = TournamentSeries.objects.filter(event=event, ladder_enabled=True).first()
    if series and not kwargs.get('new'):
        return series
    kwargs.pop('new', None)
    targets = kwargs.pop('targets', None)
    series = TournamentSeries.objects.create(event=event, name=name, ladder_enabled=True, overs=kwargs.pop('overs', 5), **kwargs)
    ladder.ensure_level_rules(series, targets)
    return series


def make_user_in_village(village: Village, full_name: str, email: str | None = None) -> User:
    email = email or f'{slug(full_name)}@test.com'
    user = User.objects.filter(email=email).first()
    if user:
        return user
    district = village.taluk.revenue_division.district
    area = Area.objects.filter(district=district, village=village, name=village.name).first()
    if area is None:
        area = Area.objects.create(district=district, village=village, name=village.name, pin_code=None)
    return User.objects.create_user(email=email, password=PASSWORD, full_name=full_name,
                                    mobile=next_mobile(), role=User.BENEFICIARY, area=area)


def add_full_squad(team: Team, tag: str):
    """11 players + 4 substitutes + 1 umpire + 1 score-card mentor (leader is player 1)."""
    plan = [(TeamMember.TYPE_PLAYER, 10), (TeamMember.TYPE_SUBSTITUTE, 4),
            (TeamMember.TYPE_UMPIRE, 1), (TeamMember.TYPE_MENTOR, 1)]
    village = ladder.team_village(team)
    for member_type, count in plan:
        for i in range(count):
            user = make_user_in_village(village, f'{tag} {member_type} {i + 1}')
            TeamMember.objects.get_or_create(team=team, user=user, defaults={
                'member_type': member_type, 'status': TeamMember.STATUS_ACCEPTED,
                'position': TeamMember.POSITION_ALL_ROUNDER if member_type in ('player', 'substitute') else ''})


def make_team(event, village: Village, name: str, *, full_squad=False, with_umpire=True) -> Team:
    leader = make_user_in_village(village, f'{name} Captain')
    team = Team.objects.filter(event=event, name=name).first()
    if team:
        return team
    team = Team.objects.create(event=event, name=name, team_leader=leader, contact_number=leader.mobile)
    TeamMember.objects.get_or_create(team=team, user=leader, defaults={
        'member_type': TeamMember.TYPE_PLAYER, 'status': TeamMember.STATUS_ACCEPTED, 'position': 'Batsman'})
    if full_squad:
        add_full_squad(team, name)
    elif with_umpire:
        # An accepted umpire + mentor so the challenge shows their names and match scoring has staff.
        for member_type, label in ((TeamMember.TYPE_UMPIRE, 'Umpire'), (TeamMember.TYPE_MENTOR, 'Mentor')):
            user = make_user_in_village(village, f'{name} {label}')
            TeamMember.objects.get_or_create(team=team, user=user, defaults={
                'member_type': member_type, 'status': TeamMember.STATUS_ACCEPTED})
    # Test fixtures stand for teams whose registration was completed (the real flow is covered in test_team_registration).
    Team.objects.filter(pk=team.pk).update(registration_status=Team.REG_REGISTERED)
    team.registration_status = Team.REG_REGISTERED
    return team


def put_on_ladder(series, team: Team, *, level='village', points=0, won=0, lost=0, played=None) -> LadderEntry:
    """Join the ladder, then place the team at `level` with `points` (for set-ups)."""
    admin = team.event.created_by
    try:
        entry = ladder.join_ladder(series, team, admin)
    except ladder.LadderError:
        entry = LadderEntry.objects.get(series=series, team=team)
    entry.level = level
    entry.points = points
    entry.won, entry.lost = won, lost
    entry.played = played if played is not None else won + lost
    entry.save()
    return entry


def complete_match(match: Match, a_score: int, b_score: int) -> Match:
    """Finish a match with a manual score and run the real completion path."""
    from rest_framework.test import APIClient
    client = APIClient(HTTP_HOST='localhost')
    client.force_authenticate(match.event.created_by)
    response = client.post(f'/api/events/matches/{match.id}/complete/',
                           {'team_a_score': a_score, 'team_b_score': b_score}, format='json')
    assert response.status_code == 200, getattr(response, 'data', response.content)
    match.refresh_from_db()
    return match
