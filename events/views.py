import datetime
from django.db import IntegrityError
import json
import logging
import os

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q

from accounts.models import User
from accounts.permissions import IsAdmin
from notifications.models import Notification
from notifications.utils import safe_notify

from .models import (
    Event, Team, TeamMember, ChallengeRequest, Tournament, TournamentSeries, Match, LadderEntry,
    TournamentTeamRegistration,
    REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES, REQUIRED_UMPIRES, REQUIRED_MENTORS,
    STAGE_INITIAL, STAGE_SEMI, STAGE_FINAL, MAX_MATCHES_PER_TOURNAMENT,
)
from .serializers import (
    EventSerializer, TeamSerializer, TeamCreateSerializer, TeamUpdateSerializer,
    TeamMemberSerializer, ChallengeRequestSerializer, AvailableUserSerializer,
    TournamentSerializer, TournamentSeriesSerializer, MatchSerializer,
)
from . import cricket, ladder, ladder_places, level_tournaments

logger = logging.getLogger(__name__)


def notify(recipient, n_type, title, message, challenge_request=None):
    safe_notify(
        recipient=recipient,
        notification_type=n_type,
        title=title,
        message=message,
        challenge_request=challenge_request,
    )


def _validate_player_photo_upload(photo):
    """Validate team-player photos without changing the broader team flow.

    The Live Score UI accepts only JPG/JPEG/PNG, and the backend enforces the
    same rule so invalid files cannot be uploaded by bypassing the browser.
    """
    if not photo:
        return
    extension = os.path.splitext(photo.name or '')[1].lower()
    allowed_extensions = {'.jpg', '.jpeg', '.png'}
    allowed_content_types = {'image/jpeg', 'image/png'}
    content_type = getattr(photo, 'content_type', '')
    if extension not in allowed_extensions or (content_type and content_type not in allowed_content_types):
        raise ValueError('Player photo must be a JPG, JPEG, or PNG image.')


def _is_event_manager(user, event):
    """Event creator or an admin can manage the event."""
    return user.is_authenticated and (user.id == event.created_by_id or user.is_admin)


def _is_match_authorized(user, match):
    """Who may operate the Live Score flow for a match: the event's
    manager (creator/admin), or the designated Umpire / Score Card Mentor
    of either competing team — the two roster roles this project already
    trusts to run/record a match."""
    if _is_event_manager(user, match.event):
        return True
    for team in (match.team_a, match.team_b):
        for member in (team.accepted_umpire, team.accepted_mentor):
            if member is not None and member.user_id == user.id:
                return True
    return False


# ── Events ───────────────────────────────────────────────────────────────

class EventsConfigView(APIView):
    """
    Tiny read-only config endpoint so the frontend knows whether the Team
    Challenge "Development/Test Mode" relaxation is active (see
    Team.can_challenge and DEVELOPMENT_MODE in core/settings.py) — used to
    show the "Development Mode" badge and isn't itself a source of truth
    for any gating decision (the backend still enforces the real rule
    server-side either way).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({'development_mode': settings.DEVELOPMENT_MODE})


class EventListCreateView(generics.ListCreateAPIView):
    serializer_class = EventSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    queryset = Event.objects.select_related('created_by').annotate(_teams_count=Count('teams', filter=Q(teams__registration_status='registered'))).order_by('-created_at', '-id')

    def get_permissions(self):
        # Anyone signed in can browse events; only admins can create them.
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        # One game per sport: tournaments (and their matches) are created
        # INSIDE it, so a second "Cricket" game would just duplicate the list.
        sport = (serializer.validated_data.get('event_type') or '').strip()
        if sport and Event.objects.filter(event_type__iexact=sport).exists():
            raise ValidationError({'detail': f'A {sport} game already exists — add tournaments inside it instead.'})
        serializer.save(created_by=self.request.user)


class EventDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = EventSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    queryset = Event.objects.select_related('created_by').all()

    def perform_update(self, serializer):
        event = self.get_object()
        if not _is_event_manager(self.request.user, event):
            raise PermissionDenied('Only the event creator or an admin can edit this event.')
        serializer.save()

    def perform_destroy(self, instance):
        if not _is_event_manager(self.request.user, instance):
            raise PermissionDenied('Only the event creator or an admin can delete this event.')
        instance.delete()


class CloseEventRegistrationView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _is_event_manager(request.user, event):
            raise PermissionDenied('Only the event creator or an admin can close registration.')

        event.status = Event.STATUS_CLOSED
        event.save(update_fields=['status'])
        return Response(EventSerializer(event, context={'request': request}).data)


class EventAvailableUsersView(APIView):
    """
    Users eligible to be added to a team for this event, i.e. users who:
      - are active
      - are not already a member of any team in this event
      - are not already a member of a team in a *different* event that
        falls on the same date (can't play two events at once)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)

        # This response lists other users' details, so limit who can read it.
        if not _is_event_manager(request.user, event) and not Team.objects.filter(
            event=event, team_leader=request.user
        ).exists():
            raise PermissionDenied('Only an event manager or team leader can view eligible users.')

        already_in_event = TeamMember.objects.filter(
            team__event=event
        ).values_list('user_id', flat=True)

        busy_same_date = TeamMember.objects.filter(
            team__event__event_date=event.event_date
        ).exclude(team__event=event).values_list('user_id', flat=True)

        excluded_ids = set(already_in_event) | set(busy_same_date)

        users = User.objects.filter(is_active=True).exclude(id__in=excluded_ids).select_related('area')
        data = AvailableUserSerializer(users, many=True, context={'request': request}).data
        return Response(data)


class EventLeaderboardView(APIView):
    """
    Registered teams for this event, ranked by wins (desc), then losses (asc),
    then squad-full-first. Rank ties share the same rank number.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)

        teams = list(
            Team.objects.filter(event=event)
            .select_related('team_leader')
            .prefetch_related('members__user', 'sponsors')
        )
        teams.sort(key=lambda t: (-t.wins, t.losses, t.name.lower()))

        rank_map = {}
        rank = 0
        prev_key = None
        for t in teams:
            key = (t.wins, t.losses)
            if key != prev_key:
                rank += 1
                prev_key = key
            rank_map[t.id] = rank

        data = TeamSerializer(teams, many=True, context={'request': request, 'rank_map': rank_map}).data
        return Response(data)


def compute_points_table(event, stage, series=None):
    """Shared by EventPointsTableView (GET) and EventAdvanceStageView
    (POST, uses this to decide who the top 4 are) — see EventPointsTableView
    for the full explanation of what's computed and the NRR simplification.
    When `series` is given, only matches belonging to that Tournament
    Series count — so e.g. "IPL" and "Test" each get their own independent
    standings and qualification, even though both are Initial Match
    fixtures under the same event.
    Returns a list of row dicts, already sorted and ranked."""
    teams_qs = Team.objects.filter(event=event)
    if series is not None:
        # A tournament's own table only lists the teams actually taking
        # part in it (joined/challenged into one of its match slots, or
        # playing one of its matches) — not every team registered for the
        # game.
        in_series = set()
        for a, b in Tournament.objects.filter(series=series).values_list('team_a_id', 'team_b_id'):
            in_series.update(t for t in (a, b) if t)
        for a, b in Match.objects.filter(series=series).values_list('team_a_id', 'team_b_id'):
            in_series.update((a, b))
        teams_qs = teams_qs.filter(id__in=in_series)
    teams = list(teams_qs)
    stats = {
        t.id: {
            'team': t.id, 'team_name': t.name, 'played': 0, 'won': 0, 'lost': 0,
            'tied': 0, 'no_result': 0, 'points': 0, 'runs_for': 0, 'overs_for': 0.0, 'runs_against': 0, 'overs_against': 0.0,
        }
        for t in teams
    }

    matches = Match.objects.filter(
        event=event, stage=stage, status=Match.STATUS_COMPLETED,
    ).filter(Q(team_a_id__in=stats.keys()) | Q(team_b_id__in=stats.keys()))
    if series is not None:
        matches = matches.filter(series=series)

    for m in matches:
        a, b = m.team_a_id, m.team_b_id
        if a not in stats or b not in stats:
            continue
        stats[a]['played'] += 1
        stats[b]['played'] += 1

        winner = None
        summary = cricket.summarize(m)
        if summary.get('active') and summary.get('winner_team'):
            winner = summary['winner_team']
            for inn in summary.get('innings', {}).values():
                batting, bowling = inn.get('batting_team'), inn.get('bowling_team')
                runs, overs = inn.get('runs', 0), inn.get('legal_balls', 0) / 6
                if batting in stats:
                    stats[batting]['runs_for'] += runs
                    stats[batting]['overs_for'] += overs
                if bowling in stats:
                    stats[bowling]['runs_against'] += runs
                    stats[bowling]['overs_against'] += overs
        elif m.team_a_score is not None and m.team_b_score is not None:
            # Non-cricket (or manually-entered) score — decides the
            # winner but contributes nothing to NRR.
            if m.team_a_score > m.team_b_score:
                winner = a
            elif m.team_b_score > m.team_a_score:
                winner = b

        win_points = series.points_for_win if isinstance(series, TournamentSeries) else 3
        loss_points = series.points_for_loss if isinstance(series, TournamentSeries) else 0
        tie_points = series.points_for_tie if isinstance(series, TournamentSeries) else 0
        no_result_points = series.points_for_no_result if isinstance(series, TournamentSeries) else 0
        if winner == a:
            stats[a]['won'] += 1
            stats[a]['points'] += win_points
            stats[b]['lost'] += 1
            stats[b]['points'] += loss_points
        elif winner == b:
            stats[b]['won'] += 1
            stats[b]['points'] += win_points
            stats[a]['lost'] += 1
            stats[a]['points'] += loss_points
        elif m.team_a_score is not None and m.team_b_score is not None and m.team_a_score == m.team_b_score:
            stats[a]['tied'] += 1
            stats[b]['tied'] += 1
            stats[a]['points'] += tie_points
            stats[b]['points'] += tie_points
        else:
            stats[a]['no_result'] += 1
            stats[b]['no_result'] += 1
            stats[a]['points'] += no_result_points
            stats[b]['points'] += no_result_points

    rows = []
    for s in stats.values():
        nrr = None
        if s['overs_for'] > 0 or s['overs_against'] > 0:
            rate_for = (s['runs_for'] / s['overs_for']) if s['overs_for'] > 0 else 0.0
            rate_against = (s['runs_against'] / s['overs_against']) if s['overs_against'] > 0 else 0.0
            nrr = round(rate_for - rate_against, 3)
        rows.append({
            'team': s['team'], 'team_name': s['team_name'],
            'played': s['played'], 'won': s['won'], 'lost': s['lost'], 'tied': s['tied'], 'no_result': s['no_result'],
            'points': s['points'], 'nrr': nrr,
        })

    rows.sort(key=lambda r: (-r['points'], -(r['nrr'] if r['nrr'] is not None else -999)))
    for i, r in enumerate(rows):
        r['rank'] = i + 1
        r['qualified'] = stage == Match._meta.get_field('stage').default and i < 4
    return rows


class EventPointsTableView(APIView):
    """
    League-style points table for one stage of an event (Initial Match /
    Semi Final / Final) — Played, Won, Lost, Points (3 per win), and Net
    Run Rate, IPL-style. Only meaningful once matches for that stage have
    been completed; the top 4 teams by (points, then NRR) are flagged
    `qualified` — but only for the Initial Match stage, where that's what
    decides who advances to the Semi Final.

    NRR here is a simplified version of the real IPL formula: runs scored
    per over actually faced, minus runs conceded per over actually
    bowled, summed across this stage's completed matches. The real IPL
    rule credits a team with the full allotted overs if they're bowled
    out early — but nothing in this app defines a fixed overs-per-match
    format, so that particular adjustment isn't possible here.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)

        stage = request.query_params.get('stage') or Match._meta.get_field('stage').default
        series_id = request.query_params.get('series') or None
        rows = compute_points_table(event, stage, series=series_id)
        return Response({'stage': stage, 'series': series_id, 'results': rows})


class EventAdvanceToSemiFinalView(APIView):
    """
    "End Initial Match" — admin-only action that reads the Initial Match
    points table and creates the 2 Semi Final matches from the top 4:
    Semi Final 1 = rank 1 vs rank 2, Semi Final 2 = rank 3 vs rank 4 (IPL style). Nothing
    else does this automatically (see EventPointsTableView) — this is the
    explicit "commit to these pairings" step.

    Idempotent: if Semi Final matches already exist for this event, it
    returns them as-is instead of creating duplicates — call it again
    after correcting results and it's a no-op until those matches are
    deleted by hand.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ladder.is_cricket_event(event):
            return Response({'detail': 'Cricket has no Initial Match / Semi Final / Final stages — teams climb the points ladder by challenging each other.'}, status=status.HTTP_400_BAD_REQUEST)

        if event.created_by_id and event.created_by_id != request.user.id and not (request.user.is_staff or request.user.is_admin):
            return Response({'detail': 'Only this event\'s admin can advance it to the Semi Final.'}, status=status.HTTP_403_FORBIDDEN)

        # Which Tournament Series' Initial Match points table to read —
        # required so e.g. "IPL" and "Test" each get their own independent
        # Semi Final, instead of qualifiers being computed across every
        # series' matches combined.
        series_id = request.data.get('series')
        series = None
        if series_id:
            try:
                series = TournamentSeries.objects.get(pk=series_id, event=event, stage=STAGE_INITIAL)
            except TournamentSeries.DoesNotExist:
                return Response({'detail': 'Tournament series not found for this event.'}, status=status.HTTP_404_NOT_FOUND)

        existing = list(Match.objects.filter(event=event, stage=STAGE_SEMI, series=series))
        if existing:
            serializer = MatchSerializer(existing, many=True, context={'request': request})
            return Response({'created': False, 'matches': serializer.data,
                              'detail': 'Semi Final matches already exist for this event.'})

        # The pairings come straight from the points table, so every Initial
        # Match in this tournament has to be finished first — otherwise the
        # "top 4" would be decided on half-played standings.
        if Match.objects.filter(
            event=event, stage=STAGE_INITIAL, series=series,
            status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE],
        ).exists():
            return Response(
                {'detail': 'Finish all Initial Matches of this tournament before setting up the Semi Final.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = compute_points_table(event, STAGE_INITIAL, series=series)
        qualifiers = [r for r in rows if r['qualified'] and r['played'] > 0]
        if len(qualifiers) < 4:
            return Response(
                {'detail': f'Need 4 qualified teams from the Initial Match points table to advance — only {len(qualifiers)} found so far.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rank1, rank2, rank3, rank4 = qualifiers[0], qualifiers[1], qualifiers[2], qualifiers[3]

        # Admin picks the date/time/venue for these two matches up front
        # (shown as a small confirm step before this call is made) — fall
        # back to a sensible default only if the frontend doesn't send one.
        today = timezone.localdate()
        match_date = request.data.get('date') or (today + datetime.timedelta(days=7))
        match_time = request.data.get('time') or '16:00'
        venue = request.data.get('venue') or event.venue

        pairings = [(rank1['team'], rank2['team']), (rank3['team'], rank4['team'])]
        created = []
        for team_a_id, team_b_id in pairings:
            match = Match.objects.create(
                event=event, series=series, team_a_id=team_a_id, team_b_id=team_b_id, stage=STAGE_SEMI,
                date=match_date, time=match_time,
                venue=venue, status=Match.STATUS_SCHEDULED,
            )
            created.append(match)

        serializer = MatchSerializer(created, many=True, context={'request': request})
        return Response({
            'created': True, 'matches': serializer.data,
            'detail': f"Semi Final set: {rank1['team_name']} vs {rank2['team_name']}, and {rank3['team_name']} vs {rank4['team_name']}.",
        }, status=status.HTTP_201_CREATED)


class EventAdvanceToFinalView(APIView):
    """
    "End Semi Final" — IPL-style progression from the 2 Semi Final matches
    to the Final, in two steps (call this endpoint again after each step
    completes to move to the next one):

      1. Once Semi Final 1 (rank1 v rank2) AND Semi Final 2 (rank3 v rank4)
         are both completed: the Semi Final 1 winner goes straight through
         to the Final. This call creates one more Semi Final-stage match —
         "Qualifier 2" — between the Semi Final 1 LOSER and the Semi
         Final 2 WINNER, to decide who joins them. The Semi Final 2 loser
         is eliminated.
      2. Once that Qualifier 2 match is completed: calling this again
         creates the Final — Semi Final 1 winner vs Qualifier 2 winner.

    Which of the two matches counts as "Qualifier 2" is determined purely
    by creation order (the 3rd stage=semi_final match for this event), not
    a separate field — so exactly 2 Semi Final matches must exist (from
    EventAdvanceToSemiFinalView) before this is ever called.

    Idempotent at each step: if the Final already exists, it's returned
    as-is; if Qualifier 2 already exists, it isn't recreated.
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _winner(match):
        if match.status != Match.STATUS_COMPLETED:
            return None
        winner_id = (match.scorecard or {}).get('winner_team')
        if winner_id == match.team_a_id:
            return match.team_a
        if winner_id == match.team_b_id:
            return match.team_b
        # Non-cricket matches (or cricket matches scored the old way) may
        # rely on team_a_score/team_b_score instead of the cricket
        # scorecard's winner_team.
        if match.team_a_score is not None and match.team_b_score is not None:
            if match.team_a_score > match.team_b_score:
                return match.team_a
            if match.team_b_score > match.team_a_score:
                return match.team_b
        return None

    @staticmethod
    def _loser(match, winner):
        return match.team_b if winner.id == match.team_a_id else match.team_a

    def post(self, request, pk):
        try:
            event = Event.objects.get(pk=pk)
        except Event.DoesNotExist:
            return Response({'detail': 'Event not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ladder.is_cricket_event(event):
            return Response({'detail': 'Cricket has no Initial Match / Semi Final / Final stages — teams climb the points ladder by challenging each other.'}, status=status.HTTP_400_BAD_REQUEST)

        if event.created_by_id and event.created_by_id != request.user.id and not (request.user.is_staff or request.user.is_admin):
            return Response({'detail': 'Only this event\'s admin can advance it to the Final.'}, status=status.HTTP_403_FORBIDDEN)

        series_id = request.data.get('series')
        series = None
        if series_id:
            try:
                series = TournamentSeries.objects.get(pk=series_id, event=event)
            except TournamentSeries.DoesNotExist:
                return Response({'detail': 'Tournament series not found for this event.'}, status=status.HTTP_404_NOT_FOUND)

        existing_final = list(Match.objects.filter(event=event, stage=STAGE_FINAL, series=series))
        if existing_final:
            serializer = MatchSerializer(existing_final, many=True, context={'request': request})
            return Response({'phase': 'final_exists', 'created': False, 'matches': serializer.data,
                              'detail': 'The Final has already been set up for this event.'})

        semi_matches = list(Match.objects.filter(event=event, stage=STAGE_SEMI, series=series).order_by('id'))
        if len(semi_matches) < 2:
            return Response(
                {'detail': 'Both Semi Final matches need to be created first — use "End Initial Match" on the Initial Match tab.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        sf1, sf2 = semi_matches[0], semi_matches[1]
        sf1_winner, sf2_winner = self._winner(sf1), self._winner(sf2)
        if sf1_winner is None or sf2_winner is None:
            return Response(
                {'detail': 'Both Semi Final matches must be completed (with a result) before advancing.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        sf1_loser = self._loser(sf1, sf1_winner)

        today = timezone.localdate()
        match_date = request.data.get('date') or (today + datetime.timedelta(days=3))
        match_time = request.data.get('time') or '16:00'
        venue = request.data.get('venue') or event.venue

        if len(semi_matches) == 2:
            # Step 1: create Qualifier 2 — Semi Final 1 loser vs Semi Final
            # 2 winner. Semi Final 1 winner waits, already through.
            qualifier2 = Match.objects.create(
                event=event, series=series, team_a=sf1_loser, team_b=sf2_winner, stage=STAGE_SEMI,
                date=match_date, time=match_time, venue=venue, status=Match.STATUS_SCHEDULED,
            )
            serializer = MatchSerializer(qualifier2, context={'request': request})
            return Response({
                'phase': 'qualifier2_created', 'created': True, 'match': serializer.data,
                'detail': (
                    f"{sf1_winner.name} goes straight to the Final. "
                    f"Qualifier 2 set: {sf1_loser.name} vs {sf2_winner.name} — winner takes the other Final spot."
                ),
            }, status=status.HTTP_201_CREATED)

        # Step 2: Qualifier 2 (the 3rd semi_final-stage match) must exist
        # and be completed before the Final can be created.
        qualifier2 = semi_matches[2]
        qualifier2_winner = self._winner(qualifier2)
        if qualifier2_winner is None:
            return Response(
                {'detail': 'Qualifier 2 must be completed (with a result) before the Final can be set up.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        final_match = Match.objects.create(
            event=event, series=series, team_a=sf1_winner, team_b=qualifier2_winner, stage=STAGE_FINAL,
            date=match_date, time=match_time, venue=venue, status=Match.STATUS_SCHEDULED,
        )
        serializer = MatchSerializer(final_match, context={'request': request})
        return Response({
            'phase': 'final_created', 'created': True, 'match': serializer.data,
            'detail': f"Final set: {sf1_winner.name} vs {qualifier2_winner.name}.",
        }, status=status.HTTP_201_CREATED)


# ── Teams ────────────────────────────────────────────────────────────────

class TeamListCreateView(generics.ListCreateAPIView):
    pagination_class = None  # the games apps read the whole list, not one 20-row page
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        qs = Team.objects.select_related('event', 'team_leader').prefetch_related(
            'members__user', 'sponsors', 'challenges_sent', 'challenges_received', 'ladder_entries',
        )
        event_id = self.request.query_params.get('event')
        if event_id:
            qs = qs.filter(event_id=event_id)
        me = self.request.user
        if not getattr(me, 'is_admin', False):
            # An incomplete registration is private to its leader: other people never see it listed as a team.
            qs = qs.filter(Q(registration_status=Team.REG_REGISTERED) | Q(team_leader=me))
        if self.request.query_params.get('mine') in ('1', 'true', 'True'):
            # Only the teams this user leads or is an accepted member of (small, fast).
            me = self.request.user
            qs = qs.filter(Q(team_leader=me) | Q(members__user=me, members__status=TeamMember.STATUS_ACCEPTED)).distinct()
        return qs

    def get_serializer_class(self):
        return TeamCreateSerializer if self.request.method == 'POST' else TeamSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        team = serializer.save(team_leader=request.user)
        # The leader is automatically part of their own squad, and doesn't
        # need to approve their own invite.
        TeamMember.objects.get_or_create(
            team=team, user=request.user,
            defaults={'status': TeamMember.STATUS_ACCEPTED},
        )
        out = TeamSerializer(team, context={'request': request})
        return Response(out.data, status=status.HTTP_201_CREATED)


class TeamDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    queryset = Team.objects.select_related('event', 'team_leader').prefetch_related('members__user', 'sponsors')

    def get_serializer_class(self):
        return TeamUpdateSerializer if self.request.method in ('PATCH', 'PUT') else TeamSerializer

    def perform_update(self, serializer):
        team = self.get_object()
        user = self.request.user
        if not (user.id == team.team_leader_id or user.is_admin):
            raise PermissionDenied('Only the team leader can edit this team.')
        serializer.save()

    def update(self, request, *args, **kwargs):
        # Respond with the full TeamSerializer representation (roster,
        # challenge status, etc.) rather than the narrow TeamUpdateSerializer
        # fields, so the Edit Team screen can refresh in place.
        super().update(request, *args, **kwargs)
        team = self.get_object()
        return Response(TeamSerializer(team, context={'request': request}).data)

    def perform_destroy(self, instance):
        user = self.request.user
        if not (user.id == instance.team_leader_id or user.is_admin):
            raise PermissionDenied('Only the team leader or an admin can delete this team.')
        instance.delete()


class TeamMembersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            team = Team.objects.get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)
        members = team.members.select_related('user').all()
        return Response(TeamMemberSerializer(members, many=True, context={'request': request}).data)


class TeamAddMembersView(APIView):
    """
    Leader invites users onto the squad. Each invite is created as PENDING —
    the invited user must accept it (see TeamMemberAcceptInviteView) before
    they count toward the roster. The team only becomes "complete"
    (is_full) once 11 Players + 4 Substitutes + 1 Umpire + 1 Score Card
    Mentor (17 total) have accepted.

    Each entry in "members" must specify the role and squad slot up front:
        {"user": 12, "member_type": "player", "position": "Batsman"}
    member_type must be one of "player" / "substitute" / "umpire" / "mentor".
    For player/substitute, position is required and must be one of
    Batsman / Bowler / All-Rounder. Umpire and mentor have no playing
    position — position is ignored (left blank) for those.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            team = Team.objects.select_related('event').get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)

        if request.user.id != team.team_leader_id and not request.user.is_admin:
            raise PermissionDenied('Only the team leader can add members.')

        entries = request.data.get('members', [])
        if isinstance(entries, str):
            try:
                entries = json.loads(entries)
            except json.JSONDecodeError:
                return Response({'detail': 'Invalid members payload.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(entries, list) or not entries:
            return Response({'detail': 'Provide a non-empty list under "members".'}, status=status.HTTP_400_BAD_REQUEST)

        # Normalize + validate each entry's shape up front.
        valid_types = {TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE, TeamMember.TYPE_UMPIRE, TeamMember.TYPE_MENTOR}
        playing_types = {TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE}
        valid_positions = {c[0] for c in TeamMember.POSITION_CHOICES}
        parsed = []
        for entry in entries:
            if isinstance(entry, dict):
                user_id = entry.get('user') or entry.get('id')
                member_type = (entry.get('member_type') or '').strip().lower()
                position = (entry.get('position') or '').strip()
                player_number = str(entry.get('player_number') or '').strip()[:20]
            else:
                # Backwards-compatible bare id — rejected, since role/type
                # are now mandatory at add-time.
                user_id = entry
                member_type = ''
                position = ''
                player_number = ''

            if not user_id:
                return Response({'detail': 'Each member entry must include a "user" id.'}, status=status.HTTP_400_BAD_REQUEST)
            if member_type not in valid_types:
                return Response({'detail': 'Each member must have member_type "player", "substitute", "umpire", or "mentor".'}, status=status.HTTP_400_BAD_REQUEST)
            if member_type in playing_types:
                if position not in valid_positions:
                    return Response({'detail': 'Players and Substitutes need a position of Batsman, Bowler, or All-Rounder.'}, status=status.HTTP_400_BAD_REQUEST)
            else:
                position = ''  # Umpire / Score Card Mentor have no playing position.

            parsed.append({'user_id': int(user_id), 'member_type': member_type, 'position': position, 'player_number': player_number})

        # Validate all uploaded player photos before creating any invitations,
        # keeping this request atomic from the user's point of view.
        for p in parsed:
            photo = request.FILES.get(f"player_photo_{p['user_id']}")
            if photo:
                if p['member_type'] not in playing_types:
                    return Response({'detail': 'Player photos are only supported for Players and Substitutes.'}, status=status.HTTP_400_BAD_REQUEST)
                try:
                    _validate_player_photo_upload(photo)
                except ValueError as e:
                    return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        member_ids = [p['user_id'] for p in parsed]

        # Slots are reserved the moment an invite is sent (not just once
        # accepted) so a leader can't over-invite beyond the roster size,
        # tracked separately per bucket: Player, Substitute, Umpire, Mentor.
        occupied_players = team.members.filter(member_type=TeamMember.TYPE_PLAYER).count()
        occupied_subs = team.members.filter(member_type=TeamMember.TYPE_SUBSTITUTE).count()
        occupied_umpires = team.members.filter(member_type=TeamMember.TYPE_UMPIRE).count()
        occupied_mentors = team.members.filter(member_type=TeamMember.TYPE_MENTOR).count()
        players_left = REQUIRED_PLAYERS - occupied_players
        subs_left = REQUIRED_SUBSTITUTES - occupied_subs
        umpires_left = REQUIRED_UMPIRES - occupied_umpires
        mentors_left = REQUIRED_MENTORS - occupied_mentors

        requested_players = sum(1 for p in parsed if p['member_type'] == TeamMember.TYPE_PLAYER)
        requested_subs = sum(1 for p in parsed if p['member_type'] == TeamMember.TYPE_SUBSTITUTE)
        requested_umpires = sum(1 for p in parsed if p['member_type'] == TeamMember.TYPE_UMPIRE)
        requested_mentors = sum(1 for p in parsed if p['member_type'] == TeamMember.TYPE_MENTOR)

        if requested_players > players_left:
            return Response({'detail': f'Only {max(players_left, 0)} Player slot(s) left on this team.'}, status=status.HTTP_400_BAD_REQUEST)
        if requested_subs > subs_left:
            return Response({'detail': f'Only {max(subs_left, 0)} Substitute slot(s) left on this team.'}, status=status.HTTP_400_BAD_REQUEST)
        if requested_umpires > umpires_left:
            return Response({'detail': f'Only {max(umpires_left, 0)} Umpire slot(s) left on this team (1 total).'}, status=status.HTTP_400_BAD_REQUEST)
        if requested_mentors > mentors_left:
            return Response({'detail': f'Only {max(mentors_left, 0)} Score Card Mentor slot(s) left on this team (1 total).'}, status=status.HTTP_400_BAD_REQUEST)

        users = list(User.objects.filter(id__in=member_ids, is_active=True))
        found_ids = {u.id for u in users}
        missing = [str(i) for i in member_ids if int(i) not in found_ids]
        if missing:
            return Response({'detail': f'User id(s) not found or inactive: {", ".join(missing)}.'}, status=status.HTTP_400_BAD_REQUEST)

        # Only flag a real conflict: committed to a DIFFERENT team whose
        # event falls on the same date. Being already pending/accepted on
        # THIS team is not a conflict — get_or_create() below handles that
        # idempotently — so the current team is excluded here. Without this
        # exclusion, re-submitting an invite for someone already on this
        # team (e.g. a fast double-click firing the request twice) was
        # incorrectly rejected as "already committed to a team on this
        # date," even though there was no real conflict.
        already_committed = set(
            TeamMember.objects.filter(
                team__event__event_date=team.event.event_date
            ).exclude(team=team).values_list('user_id', flat=True)
        )
        conflicting = [u.full_name for u in users if u.id in already_committed]
        if conflicting:
            return Response(
                {'detail': f'Already committed to a team on this date: {", ".join(conflicting)}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        users_by_id = {u.id: u for u in users}
        created = []
        for p in parsed:
            u = users_by_id[p['user_id']]
            member, was_created = TeamMember.objects.get_or_create(
                team=team, user=u,
                defaults={
                    'status': TeamMember.STATUS_PENDING,
                    'member_type': p['member_type'],
                    'position': p['position'],
                    'player_number': p.get('player_number', ''),
                },
            )
            if was_created:
                photo = request.FILES.get(f"player_photo_{p['user_id']}")
                if photo and p['member_type'] in (TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE):
                    member.player_photo = photo
                    member.save(update_fields=['player_photo'])
                created.append(member)
                # The invite is addressed to this one selected player only —
                # notify() below targets just `u`, never the rest of the
                # roster, so the message text can safely name them directly.
                # The message always names BOTH the squad slot (Player /
                # Substitute / Umpire / Score Card Mentor) and the specific
                # role, never the role alone. Playing members combine their
                # slot with the chosen position (e.g. "Substitute -
                # Bowler"); Umpire/Score Card Mentor have no separate
                # position, so their role is just their type again (e.g.
                # "Umpire - Umpire"). Both pieces come straight from what
                # the captain picked when sending this invite.
                member_type_label = member.get_member_type_display()
                role_label = member.position or member_type_label
                combined_label = f'{member_type_label} - {role_label}'
                notify(
                    u, Notification.TYPE_EVENT_TEAM_INVITE,
                    'Team invite received',
                    f'{team.team_leader.full_name} invited you to join "{team.name}"\n'
                    f'You have been selected as a {combined_label} for this team.\n'
                    f'Please join the team as a {combined_label}.',
                )

        team.refresh_from_db()
        return Response(TeamSerializer(team, context={'request': request}).data, status=status.HTTP_201_CREATED)


class TeamCompleteRegistrationView(APIView):
    """POST /teams/<id>/complete-registration/ - the leader submits the registration.

    Succeeds only when all 15 members (11 Players + 4 Substitutes) have been added; the team then becomes
    REGISTERED. Until then it stays INCOMPLETE and the leader sees "Continue Registration". Manager and
    Sponsors stay optional and play no part in this check."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            team = Team.objects.select_related('event', 'team_leader').get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)
        if request.user.id != team.team_leader_id and not request.user.is_admin:
            raise PermissionDenied('Only the team leader can submit the registration.')
        try:
            team.complete_registration()
        except ValueError as exc:
            return Response({'detail': str(exc), 'registration_progress': TeamSerializer(team, context={'request': request}).data['registration_progress']},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(TeamSerializer(team, context={'request': request}).data, status=status.HTTP_200_OK)


class TeamRemoveMemberView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            team = Team.objects.get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)

        if request.user.id != team.team_leader_id and not request.user.is_admin:
            raise PermissionDenied('Only the team leader can remove members.')

        member_id = request.data.get('member')
        if not member_id:
            return Response({'detail': 'Provide the team-member id under "member".'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            member = team.members.select_related('user').get(pk=member_id)
        except TeamMember.DoesNotExist:
            return Response({'detail': 'That member does not belong to this team.'}, status=status.HTTP_404_NOT_FOUND)

        if member.user_id == team.team_leader_id:
            return Response({'detail': 'The team leader cannot be removed from the squad.'}, status=status.HTTP_400_BAD_REQUEST)

        removed_user = member.user
        member.delete()
        team.reopen_registration_if_squad_broken()
        notify(
            removed_user, Notification.TYPE_EVENT_TEAM_MEMBER_REMOVED,
            'Removed from a team',
            f'You were removed from "{team.name}" for the event "{team.event.name}".',
        )
        return Response({'detail': 'Member removed.'}, status=status.HTTP_200_OK)


class TeamSetMemberPositionView(APIView):
    """Edit the existing Player/Substitute record in place.

    The route name is retained for backwards compatibility, but it now also
    handles the player display metadata requested by Live Score: role, optional
    player number, and JPG/JPEG/PNG photo upload/change/remove. It never creates
    another player row and does not touch match/tournament progression.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, pk, member_id):
        try:
            team = Team.objects.get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)

        if request.user.id != team.team_leader_id and not request.user.is_admin:
            raise PermissionDenied('Only the team leader can edit a member.')

        try:
            member = team.members.select_related('user').get(pk=member_id)
        except TeamMember.DoesNotExist:
            return Response({'detail': 'That member does not belong to this team.'}, status=status.HTTP_404_NOT_FOUND)

        if member.member_type not in (TeamMember.TYPE_PLAYER, TeamMember.TYPE_SUBSTITUTE):
            return Response({'detail': 'Only Player/Substitute display details can be edited here.'}, status=status.HTTP_400_BAD_REQUEST)

        update_fields = []
        if 'position' in request.data:
            position = (request.data.get('position') or '').strip()
            valid_positions = {c[0] for c in TeamMember.POSITION_CHOICES}
            if position not in valid_positions:
                return Response(
                    {'detail': 'Role must be one of: Batsman, Bowler, All-Rounder.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            member.position = position
            update_fields.append('position')

        if 'player_number' in request.data:
            member.player_number = str(request.data.get('player_number') or '').strip()[:20]
            update_fields.append('player_number')

        remove_photo_raw = request.data.get('remove_photo', False)
        remove_photo = remove_photo_raw is True or str(remove_photo_raw).lower() in {'1', 'true', 'yes', 'on'}
        photo = request.FILES.get('player_photo')
        if photo:
            try:
                _validate_player_photo_upload(photo)
            except ValueError as e:
                return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        if remove_photo and member.player_photo:
            member.player_photo.delete(save=False)
            member.player_photo = None
            update_fields.append('player_photo')

        if photo:
            # Replacing a photo should not leave the old media file orphaned.
            if member.player_photo:
                member.player_photo.delete(save=False)
            member.player_photo = photo
            if 'player_photo' not in update_fields:
                update_fields.append('player_photo')

        if not update_fields:
            return Response({'detail': 'Provide a role, player number, photo, or remove_photo change.'}, status=status.HTTP_400_BAD_REQUEST)

        member.save(update_fields=update_fields)
        return Response(TeamMemberSerializer(member, context={'request': request}).data)


class MyTeamInvitesView(APIView):
    """Pending team invites addressed to the current user, across all events."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        invites = TeamMember.objects.filter(
            user=request.user, status=TeamMember.STATUS_PENDING
        ).select_related('team', 'team__event', 'team__team_leader')
        return Response(TeamMemberSerializer(invites, many=True).data)


class _TeamMemberInviteResponseView(APIView):
    """Base for the invited user accepting/declining their own invite."""
    permission_classes = [IsAuthenticated]
    decision = None  # 'accept' / 'decline'

    def post(self, request, pk, member_id):
        try:
            team = Team.objects.select_related('event', 'team_leader').get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            member = team.members.select_related('user').get(pk=member_id)
        except TeamMember.DoesNotExist:
            return Response({'detail': 'That invite does not belong to this team.'}, status=status.HTTP_404_NOT_FOUND)

        if member.user_id != request.user.id:
            raise PermissionDenied('Only the invited user can respond to this invite.')

        if member.status != TeamMember.STATUS_PENDING:
            return Response({'detail': 'This invite has already been responded to.'}, status=status.HTTP_400_BAD_REQUEST)

        from django.utils import timezone

        if self.decision == 'decline':
            member.delete()
            team.reopen_registration_if_squad_broken()
            notify(
                team.team_leader, Notification.TYPE_EVENT_TEAM_INVITE_DECLINED,
                'Team invite declined',
                f'{request.user.full_name} declined your invite to join "{team.name}" for "{team.event.name}".',
            )
            return Response({'detail': 'Invite declined.'}, status=status.HTTP_200_OK)

        member.status = TeamMember.STATUS_ACCEPTED
        member.responded_at = timezone.now()
        member.save(update_fields=['status', 'responded_at'])
        notify(
            team.team_leader, Notification.TYPE_EVENT_TEAM_INVITE_ACCEPTED,
            'Team invite accepted',
            f'{request.user.full_name} accepted your invite to join "{team.name}" for "{team.event.name}".',
        )

        team.refresh_from_db()
        if team.is_full:
            # Squad is now complete — the team is automatically ready to
            # challenge other teams in the event.
            notify(
                team.team_leader, Notification.TYPE_EVENT_TEAM_COMPLETE,
                'Squad complete!',
                f'"{team.name}" now has a full squad ({team.max_members}/{team.max_members}) for '
                f'"{team.event.name}" and can challenge other teams.',
            )

        return Response(TeamMemberSerializer(member).data)


class TeamMemberAcceptInviteView(_TeamMemberInviteResponseView):
    decision = 'accept'


class TeamMemberDeclineInviteView(_TeamMemberInviteResponseView):
    decision = 'decline'


# ── Challenge requests ──────────────────────────────────────────────────

class ChallengeRequestListCreateView(generics.ListCreateAPIView):
    pagination_class = None  # the games apps read the whole list, not one 20-row page
    serializer_class = ChallengeRequestSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = ChallengeRequest.objects.select_related(
            'challenger_team', 'opponent_team', 'opponent_team__team_leader', 'event', 'team_leader'
        )
        user = self.request.user
        for series in TournamentSeries.objects.filter(ladder_enabled=True):
            ladder.expire_stale(series)
        if user.is_admin:
            return qs.all()
        # A regular user only ever needs to see challenges involving a team
        # they lead — not every challenge on the platform.
        return qs.filter(
            Q(challenger_team__team_leader=user) | Q(opponent_team__team_leader=user)
        )

    def perform_create(self, serializer):
        challenge = serializer.save()
        if challenge.ladder_series_id:
            return  # ladder.create_challenge already notified the opponent
        notify(
            challenge.opponent_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
            'New Team Challenge',
            f'{challenge.challenger_team.name} has challenged your team. '
            f'Umpire: {challenge.challenger_umpire.full_name if challenge.challenger_umpire else "TBD"}. '
            f'Score Card Mentor: {challenge.challenger_mentor.full_name if challenge.challenger_mentor else "TBD"}.',
            challenge_request=challenge,
        )
        if challenge.challenger_umpire_id:
            notify(
                challenge.challenger_umpire, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
                'You were selected as Umpire',
                f'You were nominated as the umpire for {challenge.challenger_team.name} in their challenge '
                f'against {challenge.opponent_team.name}.',
                challenge_request=challenge,
            )


class ChallengeRequestDetailView(generics.RetrieveAPIView):
    serializer_class = ChallengeRequestSerializer
    permission_classes = [IsAuthenticated]
    queryset = ChallengeRequest.objects.select_related(
        'challenger_team', 'opponent_team', 'event', 'team_leader'
    ).all()


class _ChallengeOpponentResponseView(APIView):
    """The opponent team's leader accepts or declines the challenge —
    Accept confirms the nominated umpire and hands the challenge to admin
    for final approval/scheduling (see ChallengeApproveView /
    ChallengeRejectView, unchanged). Decline requires a reason and, in this
    flow, does NOT terminate the challenge — the challenger swaps their
    team's Umpire roster member and resends to the same opponent (see
    ChallengeResendView) rather than being freed to challenge someone
    else."""
    permission_classes = [IsAuthenticated]
    opponent_decision = None  # ChallengeRequest.OPPONENT_ACCEPTED / OPPONENT_DECLINED

    def post(self, request, pk):
        try:
            challenge = ChallengeRequest.objects.select_related(
                'challenger_team', 'opponent_team', 'event'
            ).get(pk=pk)
        except ChallengeRequest.DoesNotExist:
            return Response({'detail': 'Challenge request not found.'}, status=status.HTTP_404_NOT_FOUND)

        if challenge.ladder_series_id:
            try:
                if self.opponent_decision == ChallengeRequest.OPPONENT_ACCEPTED:
                    ladder.accept_challenge(challenge.pk, request.user)
                else:
                    reason = request.data.get('reason') or request.data.get('rejection_reason') or ''
                    ladder.decline_challenge(challenge.pk, request.user, reason)
            except ladder.LadderError as exc:
                return _ladder_error(exc)
            challenge = ChallengeRequest.objects.get(pk=challenge.pk)
            return Response(ChallengeRequestSerializer(challenge, context={'request': request}).data)

        if request.user.id != challenge.opponent_team.team_leader_id and not request.user.is_admin:
            raise PermissionDenied('Only the challenged team\'s leader can respond to this challenge.')

        if challenge.status != ChallengeRequest.STATUS_PENDING:
            return Response({'detail': 'This challenge is already finalized.'}, status=status.HTTP_400_BAD_REQUEST)

        if challenge.opponent_status != ChallengeRequest.OPPONENT_PENDING:
            return Response(
                {'detail': f'This challenge has already been {challenge.opponent_status} by your team. '
                           f'Wait for the challenger to swap their umpire and resend.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.utils import timezone
        challenge.opponent_status = self.opponent_decision
        challenge.opponent_responded_at = timezone.now()

        if self.opponent_decision == ChallengeRequest.OPPONENT_DECLINED:
            reason = (request.data.get('reason') or request.data.get('rejection_reason') or '').strip()
            if not reason:
                return Response({'detail': 'A rejection reason is required.'}, status=status.HTTP_400_BAD_REQUEST)

            challenge.rejection_reason = reason
            challenge.save(update_fields=['opponent_status', 'opponent_responded_at', 'rejection_reason'])
            notify(
                challenge.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED,
                'Umpire rejected — pick another',
                f'"{challenge.opponent_team.name}" rejected your umpire nomination. Reason: "{reason}". '
                f'Replace your team\'s Umpire and resend the challenge.',
                challenge_request=challenge,
            )
        else:
            challenge.save(update_fields=['opponent_status', 'opponent_responded_at'])
            notify(
                challenge.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
                'Challenge accepted',
                f'"{challenge.opponent_team.name}" accepted your challenge in {challenge.event.name}. '
                f'Waiting for admin approval before the match is scheduled.',
            )
            for admin_user in User.objects.filter(role__in=['admin', 'super_admin'], is_active=True):
                notify(
                    admin_user, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
                    'Challenge needs your approval',
                    f'"{challenge.challenger_team.name}" vs "{challenge.opponent_team.name}" in {challenge.event.name} '
                    f'— both teams agreed, awaiting final approval to schedule the match.',
                )

        return Response(ChallengeRequestSerializer(challenge, context={'request': request}).data)


class ChallengeOpponentAcceptView(_ChallengeOpponentResponseView):
    opponent_decision = ChallengeRequest.OPPONENT_ACCEPTED


class ChallengeOpponentDeclineView(_ChallengeOpponentResponseView):
    opponent_decision = ChallengeRequest.OPPONENT_DECLINED


class ChallengeResendView(APIView):
    """After the opponent declines, the challenger's leader replaces their
    team's Umpire roster member (via the normal remove/add-member
    endpoints) and then resends the same challenge — opponent_status resets
    to pending, the challenger_umpire snapshot is re-derived from the
    team's now-current accepted Umpire, and the opponent is notified again.
    Repeats until the opponent accepts (see _ChallengeOpponentResponseView)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            challenge = ChallengeRequest.objects.select_related(
                'challenger_team', 'opponent_team', 'event'
            ).get(pk=pk)
        except ChallengeRequest.DoesNotExist:
            return Response({'detail': 'Challenge request not found.'}, status=status.HTTP_404_NOT_FOUND)

        if challenge.ladder_series_id:
            return Response({'detail': 'Cricket challenges cannot be resent. Send a new challenge instead.'},
                            status=status.HTTP_400_BAD_REQUEST)

        if request.user.id != challenge.challenger_team.team_leader_id:
            raise PermissionDenied('Only your team\'s leader can resend this challenge.')

        if challenge.status != ChallengeRequest.STATUS_PENDING:
            return Response({'detail': 'This challenge is already finalized.'}, status=status.HTTP_400_BAD_REQUEST)

        if challenge.opponent_status != ChallengeRequest.OPPONENT_DECLINED:
            return Response(
                {'detail': 'You can only resend after the opponent has rejected the current umpire.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        current_umpire = challenge.challenger_team.accepted_umpire
        if not current_umpire:
            return Response(
                {'detail': 'Your team has no accepted Umpire right now — add and get one accepted first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if current_umpire.user_id == challenge.challenger_umpire_id:
            return Response(
                {'detail': 'Your team\'s Umpire is still the one that was just rejected. '
                            'Replace them (remove the old Umpire and add + get acceptance from a new one) before resending.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        challenge.challenger_umpire = current_umpire.user
        challenge.challenger_mentor = getattr(challenge.challenger_team.accepted_mentor, 'user', None)
        challenge.opponent_status = ChallengeRequest.OPPONENT_PENDING
        challenge.opponent_responded_at = None
        challenge.rejection_reason = ''
        challenge.save(update_fields=[
            'challenger_umpire', 'challenger_mentor', 'opponent_status', 'opponent_responded_at', 'rejection_reason',
        ])

        notify(
            challenge.opponent_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
            'Challenge resent with a new umpire',
            f'{challenge.challenger_team.name} has replaced their umpire ({current_umpire.user.full_name}) '
            f'for their challenge against your team. Please accept or reject.',
            challenge_request=challenge,
        )
        notify(
            current_umpire.user, Notification.TYPE_EVENT_CHALLENGE_REQUEST,
            'Your challenge was resent',
            f'You are the umpire for {challenge.challenger_team.name} in their (resent) challenge '
            f'against {challenge.opponent_team.name}.',
            challenge_request=challenge,
        )

        return Response(ChallengeRequestSerializer(challenge, context={'request': request}).data)


class _ChallengeDecisionView(APIView):
    """Stage 2: admin's final approval — only once the opponent has accepted."""
    permission_classes = [IsAuthenticated, IsAdmin]
    decision_status = None
    notification_type = None
    verb = None

    def post(self, request, pk):
        try:
            challenge = ChallengeRequest.objects.select_related(
                'challenger_team', 'opponent_team', 'event'
            ).get(pk=pk)
        except ChallengeRequest.DoesNotExist:
            return Response({'detail': 'Challenge request not found.'}, status=status.HTTP_404_NOT_FOUND)

        if challenge.ladder_series_id:
            if self.decision_status == ChallengeRequest.STATUS_APPROVED:
                return Response({'detail': 'Cricket challenges need no admin approval — the match is created as soon '
                                           'as the challenged team accepts.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                ladder.cancel_challenge(challenge.pk, request.user, request.data.get('admin_note', ''))
            except ladder.LadderError as exc:
                return _ladder_error(exc)
            challenge = ChallengeRequest.objects.get(pk=challenge.pk)
            return Response(ChallengeRequestSerializer(challenge, context={'request': request}).data)

        if challenge.opponent_status != ChallengeRequest.OPPONENT_ACCEPTED:
            return Response(
                {'detail': 'The opponent team has not accepted this challenge yet — nothing for admin to approve.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if challenge.status != ChallengeRequest.STATUS_PENDING:
            return Response({'detail': f'This challenge has already been {challenge.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        # Approving fills the tournament's match slot — refuse if someone
        # else took it in the meantime (e.g. two teams joined directly).
        slot = challenge.tournament
        if (self.decision_status == ChallengeRequest.STATUS_APPROVED
                and slot and slot.stage == STAGE_INITIAL):
            taken = Match.objects.filter(tournament=slot).exclude(challenge=challenge).exclude(
                status=Match.STATUS_CANCELLED
            ).exists()
            if taken or slot.is_full:
                return Response(
                    {'detail': 'That match slot has already been filled — reject this challenge.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        from django.utils import timezone
        challenge.status = self.decision_status
        challenge.admin_note = request.data.get('admin_note', '')
        challenge.decided_by = request.user
        challenge.decided_at = timezone.now()
        challenge.save(update_fields=['status', 'admin_note', 'decided_by', 'decided_at'])

        for leader in (challenge.challenger_team.team_leader, challenge.opponent_team.team_leader):
            notify(
                leader, self.notification_type,
                f'Challenge {self.verb}',
                f'The challenge between "{challenge.challenger_team.name}" and "{challenge.opponent_team.name}" in {challenge.event.name} was {self.verb} by admin.',
            )

        # On approval, automatically schedule the match — defaults its
        # date/time/venue from the picked tournament fixture if there is
        # one, else the parent event; admins can adjust later. The match
        # also inherits the tournament's stage, so a challenge made for a
        # Semi Final fixture correctly produces a Semi Final match instead
        # of always defaulting to Initial Match.
        if self.decision_status == ChallengeRequest.STATUS_APPROVED:
            tournament = challenge.tournament
            Match.objects.get_or_create(
                challenge=challenge,
                defaults={
                    'event': challenge.event,
                    'team_a': challenge.challenger_team,
                    'team_b': challenge.opponent_team,
                    'tournament': tournament,
                    'series': tournament.series if tournament else None,
                    'stage': tournament.stage if tournament else Match._meta.get_field('stage').default,
                    'date': tournament.date if tournament else challenge.event.event_date,
                    'time': tournament.time if tournament else challenge.event.event_time,
                    'venue': tournament.venue if tournament else challenge.event.venue,
                },
            )
            # Reflect the pairing on the tournament's match slot, so it
            # shows as taken for everyone (and the "one match per team"
            # rule sees it) — keeps a team that was already waiting there.
            if tournament and tournament.stage == STAGE_INITIAL:
                teams_in_slot = [t for t in (tournament.team_a_id, tournament.team_b_id) if t]
                for team_id in (challenge.challenger_team_id, challenge.opponent_team_id):
                    if team_id not in teams_in_slot:
                        teams_in_slot.append(team_id)
                tournament.team_a_id = teams_in_slot[0]
                tournament.team_b_id = teams_in_slot[1] if len(teams_in_slot) > 1 else None
                tournament.save(update_fields=['team_a', 'team_b'])

        return Response(ChallengeRequestSerializer(challenge, context={'request': request}).data)


class ChallengeApproveView(_ChallengeDecisionView):
    decision_status = ChallengeRequest.STATUS_APPROVED
    notification_type = Notification.TYPE_EVENT_CHALLENGE_APPROVED
    verb = 'approved'


class ChallengeRejectView(_ChallengeDecisionView):
    decision_status = ChallengeRequest.STATUS_REJECTED
    notification_type = Notification.TYPE_EVENT_CHALLENGE_REJECTED
    verb = 'rejected'


# ── Tournament Series ────────────────────────────────────────────────────
# A named grouping (e.g. "IPL") admin creates first — just a name and
# description — before creating the actual dated fixtures inside it.

class TournamentSeriesListCreateView(generics.ListCreateAPIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    pagination_class = None  # the games apps read the whole list, not one 20-row page
    serializer_class = TournamentSeriesSerializer
    queryset = TournamentSeries.objects.select_related(
        'event', 'district', 'revenue_division__district', 'taluk__revenue_division__district',
        'village__taluk__revenue_division__district',
    ).all()

    def get_queryset(self):
        qs = super().get_queryset()
        event_id = self.request.query_params.get('event')
        stage = self.request.query_params.get('stage')
        if event_id:
            qs = qs.filter(event_id=event_id)
        if stage:
            qs = qs.filter(stage=stage)
        return qs

    def get_permissions(self):
        # Anyone signed in can browse series; only admins can create them.
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated()]


class TournamentSeriesDetailView(generics.RetrieveUpdateDestroyAPIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    serializer_class = TournamentSeriesSerializer
    queryset = TournamentSeries.objects.select_related(
        'event', 'district', 'revenue_division__district', 'taluk__revenue_division__district',
        'village__taluk__revenue_division__district',
    ).all()

    def get_permissions(self):
        # Anyone signed in can open a tournament; only admins change/delete it.
        if self.request.method in ('GET', 'HEAD', 'OPTIONS'):
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsAdmin()]

    def perform_destroy(self, instance):
        if instance.ladder_enabled and Match.objects.filter(series=instance).exists():
            raise ValidationError({'detail': 'This tournament already has matches, so it cannot be deleted.'})
        instance.delete()


# ── Cricket points ladder ────────────────────────────────────────────────
# Everything cricket-specific lives in events/ladder.py; these views only
# translate HTTP <-> ladder rules.  Rule violations come back as 400 with
# {"detail": "<readable reason>", "code": "<machine code>"}.

def _ladder_error(exc):
    code = 403 if exc.code == 'forbidden' else status.HTTP_400_BAD_REQUEST
    return Response({'detail': exc.message, 'code': exc.code}, status=code)


def _get_ladder_series(pk):
    try:
        return TournamentSeries.objects.select_related('event').get(pk=pk, ladder_enabled=True), None
    except TournamentSeries.DoesNotExist:
        return None, Response({'detail': 'Cricket tournament not found.'}, status=status.HTTP_404_NOT_FOUND)


def _can_see_team(user, team):
    return (user.is_admin or team.team_leader_id == user.id
            or team.members.filter(user=user, status=TeamMember.STATUS_ACCEPTED).exists())


class LadderOverviewView(APIView):
    """Levels, targets and how many teams / matches / challenges are on each."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        ladder.expire_stale(series)
        data = ladder.overview_payload(series)
        data['rules'] = {
            'top_four_size': ladder.top_cutoff(series), 'ticket_limit': ladder.ticket_limit_for(series),
            'tickets_unlimited': ladder.ticket_limit_for(series) is None, 'upset_multiplier': series.upset_multiplier,
            'rematch_cooldown_days': series.rematch_cooldown_days,
            'challenge_expiry_hours': series.challenge_expiry_hours,
            'points_for_win': series.points_for_win, 'points_for_tie': series.points_for_tie,
            'points_for_no_result': series.points_for_no_result, 'points_for_loss': series.points_for_loss,
        }
        return Response(data)


class LadderStandingsView(APIView):
    """Ranked pools.  ``?level=taluk`` narrows to one level, ``&location=<id>`` to one pool."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        level = request.query_params.get('level') or None
        if level and level not in ladder.LEVELS:
            return Response({'detail': f'level must be one of: {", ".join(ladder.LEVELS)}.'}, status=400)
        location = request.query_params.get('location')
        try:
            location = int(location) if location not in (None, '') else None
        except ValueError:
            return Response({'detail': 'location must be a number.'}, status=400)
        try:
            max_pools = int(request.query_params.get('max_pools')) if request.query_params.get('max_pools') else None
        except ValueError:
            max_pools = None
        return Response(ladder.standings_payload(series, level, location, max_pools))


class LadderEntryView(APIView):
    """One team's place in the ladder: level, rank, points, tickets, and who it
    can challenge right now (with the reason when it cannot)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        try:
            team = Team.objects.select_related('team_leader').get(pk=request.query_params.get('team'))
        except (Team.DoesNotExist, ValueError, TypeError):
            return Response({'detail': 'team is required.'}, status=400)
        if not _can_see_team(request.user, team):
            raise PermissionDenied('You can only view your own team here.')
        ladder.expire_stale(series)
        entry = ladder.my_entry_payload(series, team)
        if entry is None:
            return Response({'joined': False, 'entry': None, 'opponents': [], 'can_join': team.event_id == series.event_id
                             and not series.finalized_at, 'village_linked': ladder.team_village(team) is not None})
        return Response({
            'joined': True, 'entry': entry, 'village_linked': True,
            'opponents': ladder.opponent_options(series, team),
            'tickets': entry['tickets'],
        })


class LadderAreaView(APIView):
    """User side road-map: the team's Village -> ... -> Tamil Nadu chain and the teams +
    players inside the area it has reached (``?team=<id>``)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        try:
            team = Team.objects.select_related('team_leader').get(pk=request.query_params.get('team'))
        except (Team.DoesNotExist, ValueError, TypeError):
            return Response({'detail': 'team is required.'}, status=400)
        if not _can_see_team(request.user, team):
            raise PermissionDenied('You can only view your own team here.')
        data = ladder_places.area_payload(series, team)
        if data is None:
            return Response({'detail': 'This team has not joined the tournament yet.', 'joined': False}, status=404)
        return Response(data)


class LadderPlacesView(APIView):
    """Admin: place tree + filterable player table.
    Filters: zone, district, revenue_division, taluk, village, team, level, q, limit, offset."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        return Response(ladder_places.places_payload(series, request.query_params))


class LadderJoinView(APIView):
    """A team leader puts their team on the ladder (always starts at Village level)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        try:
            team = Team.objects.select_related('team_leader', 'event').get(pk=request.data.get('team'))
        except (Team.DoesNotExist, ValueError, TypeError):
            return Response({'detail': 'team is required.'}, status=400)
        if not team.is_registered:
            return Response({'detail': team.registration_block_reason(), 'code': 'registration_incomplete'}, status=400)
        if series.hierarchy_level:
            # Level tournament: the team applies, an admin approves it (LadderRegistrationReviewView).
            try:
                reg = level_tournaments.register_team(series, team, request.user)
            except ladder.LadderError as exc:
                return _ladder_error(exc)
            except IntegrityError as exc:
                logging.getLogger(__name__).exception('team registration failed')
                return Response({'detail': 'Could not register: the registration table does not match the model '
                                           f'({exc}). Run: python manage.py repair_registration_table'}, status=409)
            return Response({'registration': reg.id, 'status': reg.status, 'pending_approval': True},
                            status=status.HTTP_201_CREATED)
        try:
            entry = ladder.join_ladder(series, team, request.user)
        except ladder.LadderError as exc:
            return _ladder_error(exc)
        return Response({'entry': ladder.my_entry_payload(series, team), 'id': entry.id}, status=status.HTTP_201_CREATED)


class TeamLadderTournamentsView(APIView):
    """Which cricket tournaments a team is in (or is waiting to get into).

    The "Challenge Team" page uses it to open the right tournament straight away instead of
    asking the user to hunt through every tournament card.  ``state`` is ``joined`` (approved,
    on the ladder - can challenge), ``pending`` (waiting for the admin) or ``rejected``.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        team = get_object_or_404(Team.objects.select_related('team_leader'), pk=pk)
        if not _can_see_team(request.user, team):
            raise PermissionDenied('You can only view your own team here.')
        out, joined_ids = [], set()

        def row(series, state, level=''):
            place = level_tournaments.place_of(series) if series.hierarchy_level else None
            lvl = level or series.hierarchy_level or ''
            return {
                'series': series.id, 'name': series.name, 'state': state,
                'finalized': bool(series.finalized_at), 'level': lvl,
                'level_display': ladder.level_label(lvl) if lvl else '',
                'place_name': place[1] if place else None,
            }

        for entry in LadderEntry.objects.filter(team=team, series__ladder_enabled=True).select_related('series'):
            joined_ids.add(entry.series_id)
            out.append(row(entry.series, 'promoted' if ladder.is_promoted(entry) else 'joined', entry.level))
        for reg in TournamentTeamRegistration.objects.filter(team=team).exclude(series_id__in=joined_ids).select_related('series'):
            if reg.status != TournamentTeamRegistration.STATUS_APPROVED:
                out.append(row(reg.series, reg.status))
        # running tournaments first, then the newest
        out.sort(key=lambda r: (r['state'] != 'joined', r['finalized'], -r['series']))
        return Response({'team': team.id, 'tournaments': out})


class LadderRegistrationsView(APIView):
    """Registrations of a level tournament.  Admin: all (``?status=``).  Leaders: their own teams'."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        team_ids = None if request.user.is_admin else list(
            Team.objects.filter(team_leader=request.user, event_id=series.event_id).values_list('id', flat=True))
        return Response(level_tournaments.registrations_payload(series, request.query_params.get('status'), team_ids))


class LadderRegistrationReviewView(APIView):
    """Admin: approve or reject a registration — ``{"action": "approve" | "reject"}``."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request, pk, reg_id):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        action = request.data.get('action')
        if action not in ('approve', 'reject'):
            return Response({'detail': 'action must be "approve" or "reject".'}, status=400)
        try:
            reg = level_tournaments.review_registration(reg_id, request.user, action == 'approve')
        except TournamentTeamRegistration.DoesNotExist:
            return Response({'detail': 'Registration not found.'}, status=404)
        except ladder.LadderError as exc:
            return _ladder_error(exc)
        return Response({'id': reg.id, 'status': reg.status})


class LadderMatchCreateView(APIView):
    """Admin: fix a match between two approved teams of a level tournament."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        try:
            a = Team.objects.select_related('team_leader').get(pk=request.data.get('team_a'))
            b = Team.objects.select_related('team_leader').get(pk=request.data.get('team_b'))
        except (Team.DoesNotExist, ValueError, TypeError):
            return Response({'detail': 'team_a and team_b are required.'}, status=400)
        try:
            date = datetime.date.fromisoformat(request.data['date']) if request.data.get('date') else None
            time = datetime.time.fromisoformat(request.data['time']) if request.data.get('time') else None
        except ValueError:
            return Response({'detail': 'Use date YYYY-MM-DD and time HH:MM.'}, status=400)
        try:
            match = level_tournaments.create_match(series, a, b, request.user, date=date, time=time,
                                                   venue=request.data.get('venue', ''))
        except ladder.LadderError as exc:
            return _ladder_error(exc)
        return Response({'id': match.id, 'status': match.status}, status=status.HTTP_201_CREATED)


class LadderScopesView(APIView):
    """Admin: the real places a tournament of `level` can be created for, straight from the geography tables.
    ``?level=village&taluk=<id>&q=<text>`` (villages are filtered by taluk / text, max 200 rows)."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        from geo.models import CricketZone, District, RevenueDivision, Taluk, Village
        level = request.query_params.get('level', '')
        q = (request.query_params.get('q') or '').strip()
        tn = {'state__name__iexact': 'Tamil Nadu'}
        if level == 'zone':
            rows = [{'id': z.id, 'name': z.name, 'parent': f'{z.districts.count()} districts'}
                    for z in CricketZone.objects.filter(is_active=True).order_by('name')]
        elif level == 'district':
            rows = [{'id': d.id, 'name': d.name, 'parent': 'Tamil Nadu'}
                    for d in District.objects.filter(**tn).order_by('name')]
        elif level == 'revenue_division':
            qs = RevenueDivision.objects.filter(district__state__name__iexact='Tamil Nadu').select_related('district')
            if request.query_params.get('district'):
                qs = qs.filter(district_id=request.query_params['district'])
            rows = [{'id': r.id, 'name': r.name, 'parent': r.district.name} for r in qs.order_by('district__name', 'name')]
        elif level == 'taluk':
            qs = Taluk.objects.filter(revenue_division__district__state__name__iexact='Tamil Nadu').select_related(
                'revenue_division__district')
            if request.query_params.get('district'):
                qs = qs.filter(revenue_division__district_id=request.query_params['district'])
            if q:
                qs = qs.filter(name__icontains=q)
            rows = [{'id': t.id, 'name': t.name, 'parent': f'{t.revenue_division.name}, {t.revenue_division.district.name}'}
                    for t in qs.order_by('revenue_division__district__name', 'name')[:200]]
        elif level == 'village':
            qs = Village.objects.filter(taluk__revenue_division__district__state__name__iexact='Tamil Nadu').select_related(
                'taluk__revenue_division__district')
            if request.query_params.get('district'):
                qs = qs.filter(taluk__revenue_division__district_id=request.query_params['district'])
            if request.query_params.get('taluk'):
                qs = qs.filter(taluk_id=request.query_params['taluk'])
            if q:
                qs = qs.filter(name__icontains=q)
            rows = [{'id': v.id, 'name': v.name, 'parent': f'{v.taluk.name}, {v.taluk.revenue_division.district.name}'}
                    for v in qs.order_by('name')[:200]]
        elif level == 'state':
            rows = [{'id': 0, 'name': 'Tamil Nadu', 'parent': ''}]
        else:
            return Response({'detail': 'level must be village, taluk, revenue_division, district, zone or state.'}, status=400)
        return Response(rows)


class LadderTopFourView(APIView):
    """Tamil Nadu top four — the best teams at State level."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        return Response(ladder.top_four_payload(series))


class TournamentSeriesFinalizeView(APIView):
    """Admin: lock the Tamil Nadu top four (``{"reopen": true}`` to undo)."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        try:
            if request.data.get('reopen'):
                series = ladder.reopen_state(series)
            elif series.hierarchy_level:
                # Level tournament: close it and send the best teams to the next level.
                return Response(level_tournaments.qualify(series, request.user))
            else:
                series = ladder.finalize_state(series, request.user)
        except ladder.LadderError as exc:
            return _ladder_error(exc)
        return Response(ladder.top_four_payload(series))


class LadderRecalculateView(APIView):
    """Admin: re-check every team against the current targets / zone assignments."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        moved = ladder.recalculate(series)
        return Response({'promoted': moved, 'overview': ladder.overview_payload(series)})


class LadderChallengesView(APIView):
    """Challenges of one tournament.  Admins see all; leaders see their team's."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        series, err = _get_ladder_series(pk)
        if err:
            return err
        ladder.expire_stale(series)
        qs = ChallengeRequest.objects.filter(ladder_series=series).select_related(
            'challenger_team', 'opponent_team', 'opponent_team__team_leader', 'event', 'team_leader',
            'challenger_umpire', 'challenger_mentor', 'match')
        if not request.user.is_admin:
            qs = qs.filter(Q(challenger_team__team_leader=request.user) | Q(opponent_team__team_leader=request.user))
        state = request.query_params.get('status')
        if state:
            qs = qs.filter(status=state)
        return Response(ChallengeRequestSerializer(qs, many=True, context={'request': request}).data)


class TournamentSeriesAddMatchesView(APIView):
    """Admin: add more empty match slots ("Match 9", "Match 10", ...) to an
    existing tournament — the "number of matches is optional" part: a
    tournament can be created with none and filled in later, or topped up."""
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request, pk):
        try:
            series = TournamentSeries.objects.select_related('event').get(pk=pk)
        except TournamentSeries.DoesNotExist:
            return Response({'detail': 'Tournament not found.'}, status=status.HTTP_404_NOT_FOUND)
        if series.ladder_enabled:
            return Response({'detail': 'Cricket tournaments have no match slots — teams challenge each other inside the ladder.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if series.stage != STAGE_INITIAL:
            return Response({'detail': 'Match slots can only be added to an Initial Match tournament.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            count = int(request.data.get('count', 1))
        except (TypeError, ValueError):
            return Response({'detail': 'count must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)
        if count < 1:
            return Response({'detail': 'count must be at least 1.'}, status=status.HTTP_400_BAD_REQUEST)
        existing = series.fixtures.count()
        if existing + count > MAX_MATCHES_PER_TOURNAMENT:
            return Response(
                {'detail': f'A tournament can have at most {MAX_MATCHES_PER_TOURNAMENT} matches (it has {existing} now).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        created = series.add_matches(count)
        data = TournamentSerializer(created, many=True, context={'request': request}).data
        return Response({'created': len(created), 'matches': data}, status=status.HTTP_201_CREATED)


# ── Tournaments ──────────────────────────────────────────────────────────

class TournamentListCreateView(generics.ListCreateAPIView):
    pagination_class = None  # the games apps read the whole list, not one 20-row page
    serializer_class = TournamentSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    queryset = Tournament.objects.select_related('event', 'series', 'team_a', 'team_b').prefetch_related(
        'matches', 'challenge_requests',
    ).all()

    def get_queryset(self):
        qs = super().get_queryset()
        event_id = self.request.query_params.get('event')
        stage = self.request.query_params.get('stage')
        series_id = self.request.query_params.get('series')
        if event_id:
            qs = qs.filter(event_id=event_id)
        if stage:
            qs = qs.filter(stage=stage)
        if series_id:
            qs = qs.filter(series_id=series_id)
        return qs

    def get_permissions(self):
        # Anyone signed in can browse tournaments; only admins can create them.
        if self.request.method == 'POST':
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated()]

    def create(self, request, *args, **kwargs):
        event = Event.objects.filter(pk=request.data.get('event')).first()
        if event is not None and ladder.is_cricket_event(event):
            raise ValidationError({'detail': 'Cricket has no match fixtures — create the cricket tournament and let teams challenge each other.'})
        return super().create(request, *args, **kwargs)


class TournamentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = TournamentSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    queryset = Tournament.objects.select_related('event', 'series', 'team_a', 'team_b').prefetch_related(
        'matches', 'challenge_requests',
    ).all()

    def get_permissions(self):
        if self.request.method in ('GET', 'HEAD', 'OPTIONS'):
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsAdmin()]

    def perform_destroy(self, instance):
        # A match slot that teams have already joined (or that has a match)
        # can't be silently thrown away.
        if instance.registered_teams_count or instance.matches.exists():
            raise ValidationError('This match already has teams — it can\'t be removed.')
        instance.delete()


class TournamentRegisterTeamView(APIView):
    """Initial Match only: a team leader registers their own team directly
    for a specific Initial Match tournament (e.g. "T22") — no challenge, no
    admin approval. The first team to register becomes team_a, the second
    becomes team_b; the moment both are filled, a Match is auto-created
    (using the tournament's placeholder date/time/venue) so Cricket Live
    Score can start."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            tournament = Tournament.objects.select_related('event').get(pk=pk)
        except Tournament.DoesNotExist:
            return Response({'detail': 'Tournament not found.'}, status=status.HTTP_404_NOT_FOUND)

        if ladder.is_cricket_event(tournament.event):
            return Response({'detail': 'Cricket teams join the tournament ladder instead of a match slot.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if tournament.stage != STAGE_INITIAL:
            return Response(
                {'detail': 'Only Initial Match tournaments accept direct team registration.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        team_id = request.data.get('team')
        if not team_id:
            return Response({'detail': 'team is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            team = Team.objects.get(pk=team_id)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.'}, status=status.HTTP_404_NOT_FOUND)
        if not team.is_registered:
            return Response({'detail': team.registration_block_reason(), 'code': 'registration_incomplete'},
                            status=status.HTTP_400_BAD_REQUEST)

        if team.event_id != tournament.event_id:
            return Response({'detail': 'This team belongs to a different game.'}, status=status.HTTP_400_BAD_REQUEST)
        if team.team_leader_id != request.user.id and not request.user.is_admin:
            return Response({'detail': 'Only the team leader can register this team.'}, status=status.HTTP_403_FORBIDDEN)
        if team.id in (tournament.team_a_id, tournament.team_b_id):
            return Response({'detail': 'This team is already registered for this tournament.'}, status=status.HTTP_400_BAD_REQUEST)
        if tournament.is_full:
            return Response({'detail': 'This tournament already has its 2 teams.'}, status=status.HTTP_400_BAD_REQUEST)
        if tournament.matches.exclude(status=Match.STATUS_CANCELLED).exists():
            return Response({'detail': 'This match has already been set up.'}, status=status.HTTP_400_BAD_REQUEST)
        if tournament.challenge_requests.filter(status=ChallengeRequest.STATUS_PENDING).exists():
            return Response(
                {'detail': 'A challenge is already in progress for this match.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # A team that's mid-challenge, or already locked into an approved
        # match, can't also take a slot by joining directly.
        if team.is_matched or team.has_active_challenge:
            return Response(
                {'detail': 'Your team already has an active challenge or match, so it cannot join another one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # A team registers for exactly ONE tournament, ever. Once registered
        # anywhere (this tournament or any other), it can never register
        # again — including re-registering here after being removed, or
        # signing up for a second Initial Match tournament.
        already_elsewhere = Tournament.objects.filter(
            Q(team_a=team) | Q(team_b=team)
        ).exclude(pk=tournament.pk).exists()
        if already_elsewhere:
            return Response(
                {'detail': 'This team is already registered in another tournament and cannot register again.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not tournament.team_a_id:
            tournament.team_a = team
        else:
            tournament.team_b = team
        tournament.save(update_fields=['team_a', 'team_b'])

        match = None
        if tournament.is_full:
            match, _ = Match.objects.get_or_create(
                tournament=tournament,
                defaults={
                    'event': tournament.event,
                    'series': tournament.series,
                    'stage': STAGE_INITIAL,
                    'team_a': tournament.team_a,
                    'team_b': tournament.team_b,
                    'date': tournament.date,
                    'time': tournament.time,
                    'venue': tournament.venue,
                },
            )

        out = TournamentSerializer(tournament, context={'request': request}).data
        return Response({
            'tournament': out,
            'match': MatchSerializer(match, context={'request': request}).data if match else None,
        }, status=status.HTTP_200_OK)



class TournamentLeaveTeamView(APIView):
    """A team that joined a match slot can step back out — right up until the
    match is LOCKED (both teams approved, so its Match exists). If another
    team's challenge for the slot is still pending, leaving cancels it and the
    challenger is told, so nobody is left stuck."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            slot = Tournament.objects.get(pk=pk)
        except Tournament.DoesNotExist:
            return Response({'detail': 'Match not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ladder.is_cricket_event(slot.event):
            return Response({'detail': 'Cricket has no match slots to leave.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            team = Team.objects.select_related('team_leader').get(pk=request.data.get('team'))
        except (Team.DoesNotExist, ValueError, TypeError):
            return Response({'detail': 'team is required.'}, status=status.HTTP_400_BAD_REQUEST)

        if team.team_leader_id != request.user.id and not request.user.is_admin:
            return Response({'detail': 'Only the team leader can take this team out of a match.'}, status=status.HTTP_403_FORBIDDEN)
        if team.id not in (slot.team_a_id, slot.team_b_id):
            return Response({'detail': 'This team is not in this match.'}, status=status.HTTP_400_BAD_REQUEST)
        # Locked = the match was approved through a challenge, or it has
        # already started. A match made by two teams joining directly (no
        # approval step yet) is still scheduled and can be undone.
        live_matches = list(slot.matches.exclude(status=Match.STATUS_CANCELLED))
        if any(m.status != Match.STATUS_SCHEDULED or m.challenge_id for m in live_matches):
            return Response(
                {'detail': 'This match is locked — both teams are approved, so it can no longer be left.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for m in live_matches:
            m.delete()

        pending = list(slot.challenge_requests.filter(status=ChallengeRequest.STATUS_PENDING)
                       .select_related('challenger_team__team_leader'))
        for ch in pending:
            ch.status = ChallengeRequest.STATUS_REJECTED
            ch.admin_note = f'{team.name} left the match before it was locked.'
            ch.decided_at = timezone.now()
            ch.save(update_fields=['status', 'admin_note', 'decided_at'])
            notify(
                ch.challenger_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED,
                'Challenge cancelled',
                f'"{team.name}" left {slot.name}, so your challenge was cancelled. You can join or challenge another match.',
                challenge_request=ch,
            )

        if slot.team_a_id == team.id:
            slot.team_a = None
        if slot.team_b_id == team.id:
            slot.team_b = None
        if not slot.team_a_id and slot.team_b_id:      # the remaining team takes the first spot
            slot.team_a, slot.team_b = slot.team_b, None
        slot.save(update_fields=['team_a', 'team_b'])
        return Response({'tournament': TournamentSerializer(slot, context={'request': request}).data,
                         'cancelled_challenges': len(pending)})


class ChallengeWithdrawView(APIView):
    """The challenger takes their challenge back — allowed until the admin
    approves it (that is the moment the match locks)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            ch = ChallengeRequest.objects.select_related(
                'challenger_team__team_leader', 'opponent_team__team_leader').get(pk=pk)
        except ChallengeRequest.DoesNotExist:
            return Response({'detail': 'Challenge request not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ch.ladder_series_id:
            try:
                ladder.withdraw_challenge(ch.pk, request.user)
            except ladder.LadderError as exc:
                return _ladder_error(exc)
            ch = ChallengeRequest.objects.get(pk=ch.pk)
            return Response(ChallengeRequestSerializer(ch, context={'request': request}).data)
        if ch.challenger_team.team_leader_id != request.user.id and not request.user.is_admin:
            raise PermissionDenied('Only the challenging team\'s leader can withdraw this challenge.')
        if ch.status == ChallengeRequest.STATUS_APPROVED:
            return Response({'detail': 'This match is locked — both teams are approved, so the challenge can no longer be withdrawn.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if ch.status != ChallengeRequest.STATUS_PENDING:
            return Response({'detail': 'This challenge is already closed.'}, status=status.HTTP_400_BAD_REQUEST)
        ch.status = ChallengeRequest.STATUS_REJECTED
        ch.admin_note = f'Withdrawn by {ch.challenger_team.name}.'
        ch.decided_at = timezone.now()
        ch.save(update_fields=['status', 'admin_note', 'decided_at'])
        notify(
            ch.opponent_team.team_leader, Notification.TYPE_EVENT_CHALLENGE_REJECTED,
            'Challenge withdrawn',
            f'"{ch.challenger_team.name}" withdrew their challenge against your team.',
            challenge_request=ch,
        )
        return Response(ChallengeRequestSerializer(ch, context={'request': request}).data)


# ── Matches ──────────────────────────────────────────────────────────────

class MatchListView(generics.ListAPIView):
    """Match schedule for an event — auto-populated on challenge approval."""
    pagination_class = None  # the games apps read the whole list, not one 20-row page
    serializer_class = MatchSerializer
    permission_classes = [IsAuthenticated]
    queryset = Match.objects.select_related('event', 'team_a', 'team_b', 'tournament', 'series').all()

    def get_queryset(self):
        qs = super().get_queryset()
        event_id = self.request.query_params.get('event')
        stage = self.request.query_params.get('stage')
        tournament_id = self.request.query_params.get('tournament')
        series_id = self.request.query_params.get('series')
        if event_id:
            qs = qs.filter(event_id=event_id)
        if stage:
            qs = qs.filter(stage=stage)
        if tournament_id:
            qs = qs.filter(tournament_id=tournament_id)
        if series_id:
            qs = qs.filter(series_id=series_id)
        level = self.request.query_params.get('ladder_level')
        if level:
            qs = qs.filter(ladder_level=level)
        team_id = self.request.query_params.get('team')
        if team_id:
            qs = qs.filter(Q(team_a_id=team_id) | Q(team_b_id=team_id))
        match_status = self.request.query_params.get('status')
        if match_status:
            qs = qs.filter(status=match_status)
        # ?limit=N&offset=M keeps big tournaments fast (newest first).
        try:
            limit = int(self.request.query_params.get('limit', 0))
            offset = int(self.request.query_params.get('offset', 0))
        except ValueError:
            limit = offset = 0
        if limit > 0:
            qs = qs.order_by('-id')[offset:offset + min(limit, 500)]
        return qs


class MatchDetailView(generics.RetrieveUpdateAPIView):
    """Lets an event manager/admin adjust date, time, venue, status, or scores."""
    serializer_class = MatchSerializer
    permission_classes = [IsAuthenticated]
    queryset = Match.objects.select_related('event', 'team_a', 'team_b').all()

    def perform_update(self, serializer):
        match = self.get_object()
        if not _is_event_manager(self.request.user, match.event):
            raise PermissionDenied('Only the event creator or an admin can update this match.')
        if match.ladder_processed_at and {'status', 'team_a_score', 'team_b_score'} & set(serializer.validated_data):
            raise ValidationError({'detail': 'This match is already counted in the points ladder and can no longer be changed.'})
        with transaction.atomic():
            saved = serializer.save()
            if saved.ladder_level and saved.status == Match.STATUS_COMPLETED:
                ladder.apply_match_result(saved)


class MatchGoLiveView(APIView):
    """Moves a Scheduled match to Live, once it actually starts. Unlocks
    the Live Score option for the admin/authorized scorer (event manager,
    or either team's Umpire / Score Card Mentor)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            match = Match.objects.select_related('event', 'team_a', 'team_b').get(pk=pk)
        except Match.DoesNotExist:
            return Response({'detail': 'Match not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _is_match_authorized(request.user, match):
            raise PermissionDenied('Only the event admin, umpire, or score card mentor can start this match.')

        if match.status != Match.STATUS_SCHEDULED:
            return Response({'detail': f'Only a Scheduled match can go Live (this one is {match.status}).'}, status=status.HTTP_400_BAD_REQUEST)

        match.status = Match.STATUS_LIVE
        match.save(update_fields=['status'])

        for leader in (match.team_a.team_leader, match.team_b.team_leader):
            notify(
                leader, Notification.TYPE_EVENT_CHALLENGE_APPROVED,
                'Match is live',
                f'{match.team_a.name} vs {match.team_b.name} in {match.event.name} has started. Follow the Live Score.',
            )

        return Response(MatchSerializer(match, context={'request': request}).data)


class MatchUpdateScoreView(APIView):
    """Lets the admin/authorized scorer manually enter and update the
    running score for a Live (or already Scheduled, in case scoring
    starts before someone remembers to hit "Go Live") match."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            match = Match.objects.select_related('event', 'team_a', 'team_b').get(pk=pk)
        except Match.DoesNotExist:
            return Response({'detail': 'Match not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _is_match_authorized(request.user, match):
            raise PermissionDenied('Only the event admin, umpire, or score card mentor can update the score.')

        if match.status not in (Match.STATUS_LIVE, Match.STATUS_SCHEDULED):
            return Response({'detail': f'Scores can only be updated for a Live match (this one is {match.status}).'}, status=status.HTTP_400_BAD_REQUEST)

        update_fields = []
        for field in ('team_a_score', 'team_b_score'):
            if field in request.data:
                value = request.data.get(field)
                if value in (None, ''):
                    setattr(match, field, None)
                else:
                    try:
                        value = int(value)
                    except (TypeError, ValueError):
                        return Response({'detail': f'{field} must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)
                    if value < 0:
                        return Response({'detail': f'{field} cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
                    setattr(match, field, value)
                update_fields.append(field)

        if not update_fields:
            return Response({'detail': 'Provide team_a_score and/or team_b_score.'}, status=status.HTTP_400_BAD_REQUEST)

        match.save(update_fields=update_fields)
        return Response(MatchSerializer(match, context={'request': request}).data)


class _MatchCricketBaseView(APIView):
    """Shared lookup/permission check for the ball-by-ball cricket
    scoring endpoints below."""
    permission_classes = [IsAuthenticated]

    def get_match(self, request, pk):
        try:
            match = Match.objects.select_related('event', 'team_a', 'team_b').get(pk=pk)
        except Match.DoesNotExist:
            return None, Response({'detail': 'Match not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _is_match_authorized(request.user, match):
            return None, Response(
                {'detail': 'Only the event admin, umpire, or score card mentor can score this match.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if match.status not in (Match.STATUS_LIVE, Match.STATUS_SCHEDULED):
            return None, Response(
                {'detail': f'Cricket scoring is only available for a Live match (this one is {match.status}).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return match, None


def _accepted_playing_members(team):
    """Registered playing XI keyed by the existing TeamMember id."""
    rows = TeamMember.objects.filter(
        team=team,
        status=TeamMember.STATUS_ACCEPTED,
        member_type=TeamMember.TYPE_PLAYER,
    ).select_related('user')
    return {member.id: member for member in rows}


def _accepted_bowling_members(team):
    rows = TeamMember.objects.filter(
        team=team,
        status=TeamMember.STATUS_ACCEPTED,
        member_type=TeamMember.TYPE_PLAYER,
        position__in=(TeamMember.POSITION_BOWLER, TeamMember.POSITION_ALL_ROUNDER),
    ).select_related('user')
    return {member.id: member for member in rows}


def _resolve_registered_member(team, *, member_id=None, name=None, bowling=False, required=True):
    """Resolve one existing registered roster member.

    TeamMember.id is authoritative for new Live Score requests.  Older live
    scorecards, however, may contain a missing/stale numeric id while still
    carrying the correct registered player's name.  Do not make an active
    match unusable just because that legacy id cannot be found: fall back to a
    *unique* registered name on the same required team.  Ambiguous names are
    still rejected, so this never guesses or admits an opponent/unregistered
    player.
    """
    members = _accepted_bowling_members(team) if bowling else _accepted_playing_members(team)
    cleaned_name = (name or '').strip()

    if member_id not in (None, ''):
        try:
            parsed_id = int(member_id)
        except (TypeError, ValueError):
            parsed_id = None
        if parsed_id is not None:
            member = members.get(parsed_id)
            if member:
                return member
        # Legacy compatibility: an old scorecard can have a stale/non-TeamMember
        # id.  If it also has a unique name that belongs to this exact roster,
        # resolve that member instead of returning a 400 for every next ball.
        if cleaned_name:
            matches = [m for m in members.values() if m.user.full_name == cleaned_name]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                raise ValueError('Multiple registered players have that name. Select the player by id.')
        if required:
            role = 'bowler' if bowling else 'player'
            raise ValueError(f'That registered {role} does not belong to the required team.')
        return None

    if cleaned_name:
        matches = [m for m in members.values() if m.user.full_name == cleaned_name]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError('Multiple registered players have that name. Select the player by id.')

    if required:
        raise ValueError('Select a registered player from the required team.')
    return None


def _member_from_innings(team, innings, prefix, *, bowling=False):
    try:
        return _resolve_registered_member(
            team,
            member_id=innings.get(f'{prefix}_id'),
            name=innings.get(prefix),
            bowling=bowling,
        )
    except ValueError:
        # Compatibility for an innings that was started before bowling-role
        # enforcement existed.  Let that already-persisted registered XI member
        # finish the current over; init/new-over selection remains strict and
        # only offers Bowler/All-Rounder players.
        if bowling and prefix == 'bowler':
            return _resolve_registered_member(
                team,
                member_id=innings.get(f'{prefix}_id'),
                name=innings.get(prefix),
                bowling=False,
            )
        raise


def _validate_lineup(match, batting_team_id, data):
    batting_team = match.team_a if batting_team_id == match.team_a_id else match.team_b
    bowling_team = match.team_b if batting_team_id == match.team_a_id else match.team_a

    striker = _resolve_registered_member(
        batting_team, member_id=data.get('striker_id'), name=data.get('striker')
    )
    non_striker = _resolve_registered_member(
        batting_team, member_id=data.get('non_striker_id'), name=data.get('non_striker')
    )
    bowler = _resolve_registered_member(
        bowling_team, member_id=data.get('bowler_id'), name=data.get('bowler'), bowling=True
    )
    if striker.id == non_striker.id:
        raise ValueError('Striker and non-striker must be different registered players.')
    return striker, non_striker, bowler


def _validate_live_ball_players(match, innings, request_data, event):
    batting_team = match.team_a if innings['batting_team'] == match.team_a_id else match.team_b
    bowling_team = match.team_a if innings['bowling_team'] == match.team_a_id else match.team_b

    current_striker = _member_from_innings(batting_team, innings, 'striker')
    current_non_striker = _member_from_innings(batting_team, innings, 'non_striker')
    current_bowler = _member_from_innings(bowling_team, innings, 'bowler', bowling=True)

    # A scorer cannot spoof a different striker. The id field is authoritative;
    # old name payloads are accepted only for backwards compatibility.
    submitted_striker = _resolve_registered_member(
        batting_team,
        member_id=request_data.get('striker_id'),
        name=request_data.get('striker'),
        required=False,
    )
    if submitted_striker and submitted_striker.id != current_striker.id:
        raise ValueError('The submitted striker does not match the current striker.')

    if innings.get('awaiting_bowler'):
        selected_bowler = _resolve_registered_member(
            bowling_team,
            member_id=request_data.get('bowler_id'),
            name=request_data.get('bowler'),
            bowling=True,
        )
    else:
        selected_bowler = current_bowler
        submitted_bowler = _resolve_registered_member(
            bowling_team,
            member_id=request_data.get('bowler_id'),
            name=request_data.get('bowler'),
            bowling=True,
            required=False,
        )
        if submitted_bowler and submitted_bowler.id != current_bowler.id:
            raise ValueError('Bowler can only be changed after six legal balls.')

    out_member = new_member = None
    if event == cricket.WICKET_EVENT:
        out_member = _resolve_registered_member(
            batting_team,
            member_id=request_data.get('out_batsman_id'),
            name=request_data.get('out_batsman'),
            required=False,
        ) or current_striker

        if out_member.id not in {current_striker.id, current_non_striker.id}:
            raise ValueError('The dismissed player must be one of the current batsmen.')

        wicket_type = (request_data.get('wicket_type') or '').strip()
        if wicket_type not in ('Run Out', 'Other') and out_member.id != current_striker.id:
            raise ValueError('Only a Run Out/Other dismissal can remove the non-striker.')

        stats = cricket.compute_innings_stats(innings)
        if stats['wickets'] < cricket.MAX_WICKETS - 1:
            new_member = _resolve_registered_member(
                batting_team,
                member_id=request_data.get('new_batsman_id'),
                name=request_data.get('new_batsman'),
            )
            batted_ids = {
                row.get('player_id') for row in stats.get('batter_stats', [])
                if row.get('player_id') is not None
            }
            batted_names = {row.get('name') for row in stats.get('batter_stats', []) if row.get('name')}
            if new_member.id in {current_striker.id, current_non_striker.id}:
                raise ValueError('That batsman is already currently batting.')
            if new_member.id in batted_ids or (not batted_ids and new_member.user.full_name in batted_names):
                raise ValueError('Select a registered batsman who has not batted in this innings.')

    return current_striker, selected_bowler, out_member, new_member


class MatchCricketInitView(_MatchCricketBaseView):
    """Starts ball-by-ball scoring on a Live match.

    The toss comes first: the scorer says which team won it (``toss_winner``)
    and whether that team chose to ``bat`` or ``bowl`` (``toss_decision``).
    Who bats first is *derived* from that — it is never picked directly —
    and then the opening striker / non-striker / bowler are validated
    against the derived batting and bowling sides."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err

        if (match.scorecard or {}).get('innings'):
            return Response({'detail': 'Scoring has already started for this match.'}, status=status.HTTP_400_BAD_REQUEST)

        data = request.data
        tournament_level = (data.get('tournament_level') or '').strip()
        raw_overs = data.get('max_overs')
        # The admin assigns overs / level on the tournament — those win over
        # whatever the scorer's client sent.
        if match.series_id and match.series.overs:
            raw_overs = match.series.overs
        if match.series_id and match.series.tournament_level:
            tournament_level = match.series.tournament_level
        if match.ladder_level:
            # Ladder matches are labelled with their ladder level ("Taluk Level" ...).
            tournament_level = ladder.level_label(match.ladder_level)

        # ── Toss ──────────────────────────────────────────────────────────
        raw_winner = data.get('toss_winner')
        toss_decision = (data.get('toss_decision') or '').strip().lower()
        if raw_winner in (None, '') or not toss_decision:
            return Response({'detail': 'Record the toss first: which team won it, and whether they chose to bat or bowl.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            toss_winner = int(raw_winner)
        except (TypeError, ValueError):
            return Response({'detail': 'toss_winner must be one of the two teams in this match.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            batting_team, bowling_team = cricket.resolve_toss(match.team_a_id, match.team_b_id, toss_winner, toss_decision)
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            max_overs = int(raw_overs)
        except (TypeError, ValueError):
            return Response({'detail': 'Select a valid number of overs for this match.'}, status=status.HTTP_400_BAD_REQUEST)

        if max_overs < 1 or max_overs > 100:
            return Response({'detail': 'Overs must be between 1 and 100.'}, status=status.HTTP_400_BAD_REQUEST)
        # A level fixed by the ladder or by the admin on the tournament is already decided; otherwise the scorer's
        # choice must be one of the four current levels (Village / Taluk / Revenue Division / District).
        level_is_fixed = bool(match.ladder_level or (match.series_id and match.series.tournament_level))
        if not level_is_fixed and tournament_level not in cricket.TOURNAMENT_LEVELS:
            return Response({'detail': f'tournament_level must be one of: {", ".join(cricket.TOURNAMENT_LEVELS)}.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            striker, non_striker, bowler = _validate_lineup(match, batting_team, data)
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        summary = cricket.init_scorecard(
            match,
            batting_team,
            bowling_team,
            striker.id,
            striker.user.full_name,
            non_striker.id,
            non_striker.user.full_name,
            bowler.id,
            bowler.user.full_name,
            max_overs=max_overs,
            tournament_level=tournament_level,
            toss_winner_team=toss_winner,
            toss_decision=toss_decision,
        )
        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


def _auto_complete_cricket_match(match, summary):
    """If the 2nd innings just crossed the target (or ended all-out), the
    result is already decided — finish the match automatically instead of
    waiting for the scorer to press "Complete"."""
    second = summary.get('innings', {}).get('2')
    if not second:
        return summary

    target = summary.get('target')
    chase_over = target is not None and second['runs'] >= target
    all_out = second.get('all_out')
    max_overs = summary.get('max_overs')
    overs_complete = bool(max_overs and second.get('legal_balls', 0) >= max_overs * cricket.BALLS_PER_OVER)

    if not (chase_over or all_out or overs_complete):
        return summary

    with transaction.atomic():
        cricket.finalize_result(match)
        match.status = Match.STATUS_COMPLETED
        match.save(update_fields=['status', 'team_a_score', 'team_b_score', 'scorecard'])

        winner_id = match.scorecard.get('winner_team')
        if winner_id is not None:
            winner = match.team_a if winner_id == match.team_a_id else match.team_b
            loser = match.team_b if winner is match.team_a else match.team_a
            winner.wins += 1
            winner.save(update_fields=['wins'])
            loser.losses += 1
            loser.save(update_fields=['losses'])

        # Cricket ladder: award points + promote (no-op for other matches).
        ladder.apply_match_result(match)

    return cricket.summarize(match)


class MatchCricketBallView(_MatchCricketBaseView):
    """Records one ball (0/1/2/3/4/6/wd/nb/b/lb/w) against the current
    innings and returns the fully recomputed scorecard. If this ball
    decides the match (target chased down, or the chasing team is bowled
    out), the match is auto-marked Completed with the winner recorded."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err

        event = (request.data.get('event') or '').strip().lower()
        if event not in cricket.ALL_EVENTS:
            return Response({'detail': f'Unknown scoring event "{event}".'}, status=status.HTTP_400_BAD_REQUEST)

        wicket_type = (request.data.get('wicket_type') or '').strip() or None
        if event == cricket.WICKET_EVENT and wicket_type and wicket_type not in cricket.WICKET_TYPES:
            return Response({'detail': f'wicket_type must be one of: {", ".join(cricket.WICKET_TYPES)}.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            innings = (match.scorecard or {}).get('innings', {}).get(str((match.scorecard or {}).get('current_innings', 1)))
            if not innings:
                raise ValueError('Start the innings before recording balls.')
            striker, bowler, out_member, new_member = _validate_live_ball_players(match, innings, request.data, event)
            summary = cricket.apply_ball(
                match,
                event,
                batsman_id=striker.id,
                batsman=striker.user.full_name,
                bowler_id=bowler.id,
                bowler=bowler.user.full_name,
                out_batsman_id=out_member.id if out_member else None,
                out_batsman=out_member.user.full_name if out_member else None,
                wicket_type=wicket_type,
                new_batsman_id=new_member.id if new_member else None,
                new_batsman=new_member.user.full_name if new_member else None,
            )
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        summary = _auto_complete_cricket_match(match, summary)
        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


class MatchCricketEditBallView(_MatchCricketBaseView):
    """Corrects a specific already-recorded ball in the CURRENT innings —
    not just the last one. Identified by its position (`index`, 0-based)
    in that innings' ball history, as returned in each history entry.
    Never touches a completed match (get_match already restricts scoring
    to a Live/Scheduled match) or any other innings/match's results — it
    replaces one ball in place and the score is re-derived from the
    corrected list, so it's always correct after the edit."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err

        index = request.data.get('index')
        try:
            index = int(index)
        except (TypeError, ValueError):
            return Response({'detail': 'index (the ball\'s position in the current innings) is required.'}, status=status.HTTP_400_BAD_REQUEST)

        event = (request.data.get('event') or '').strip().lower()
        if event not in cricket.ALL_EVENTS:
            return Response({'detail': f'Unknown scoring event "{event}".'}, status=status.HTTP_400_BAD_REQUEST)

        wicket_type = (request.data.get('wicket_type') or '').strip() or None
        if event == cricket.WICKET_EVENT and wicket_type and wicket_type not in cricket.WICKET_TYPES:
            return Response({'detail': f'wicket_type must be one of: {", ".join(cricket.WICKET_TYPES)}.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            innings = (match.scorecard or {}).get('innings', {}).get(str((match.scorecard or {}).get('current_innings', 1)))
            if not innings:
                raise ValueError('No active innings to edit.')
            out_member = new_member = None
            if event == cricket.WICKET_EVENT:
                batting_team = match.team_a if innings['batting_team'] == match.team_a_id else match.team_b
                pre_striker, pre_non_striker, pre_stats = cricket.state_before_ball(innings, index)

                out_member = _resolve_registered_member(
                    batting_team,
                    member_id=request.data.get('out_batsman_id') or pre_striker.get('id'),
                    name=request.data.get('out_batsman') or pre_striker.get('name'),
                )
                active_ids = {pre_striker.get('id'), pre_non_striker.get('id')} - {None}
                active_names = {pre_striker.get('name'), pre_non_striker.get('name')} - {None}
                if active_ids:
                    if out_member.id not in active_ids:
                        raise ValueError('The dismissed player must be one of the batsmen active for that ball.')
                elif out_member.user.full_name not in active_names:
                    raise ValueError('The dismissed player must be one of the batsmen active for that ball.')

                striker_matches = (
                    out_member.id == pre_striker.get('id')
                    if pre_striker.get('id') is not None
                    else out_member.user.full_name == pre_striker.get('name')
                )
                if wicket_type not in ('Run Out', 'Other') and not striker_matches:
                    raise ValueError('Only a Run Out/Other dismissal can remove the non-striker.')

                if pre_stats['wickets'] < cricket.MAX_WICKETS - 1:
                    new_member = _resolve_registered_member(
                        batting_team,
                        member_id=request.data.get('new_batsman_id'),
                        name=request.data.get('new_batsman'),
                    )
                    batted_ids = {
                        row.get('player_id') for row in pre_stats.get('batter_stats', [])
                        if row.get('player_id') is not None
                    }
                    batted_names = {
                        row.get('name') for row in pre_stats.get('batter_stats', []) if row.get('name')
                    }
                    if new_member.id in active_ids:
                        raise ValueError('That new batsman was already batting at this point in the innings.')
                    if new_member.id in batted_ids or (not batted_ids and new_member.user.full_name in batted_names):
                        raise ValueError('Select a registered batsman who had not batted at this point in the innings.')
                if not wicket_type:
                    raise ValueError('Select a wicket type.')

            summary = cricket.edit_ball(
                match,
                index,
                event,
                out_batsman_id=out_member.id if out_member else None,
                out_batsman=out_member.user.full_name if out_member else None,
                wicket_type=wicket_type,
                new_batsman_id=new_member.id if new_member else None,
                new_batsman=new_member.user.full_name if new_member else None,
            )
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        summary = _auto_complete_cricket_match(match, summary)
        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


class MatchCricketUndoView(_MatchCricketBaseView):
    """Removes the last recorded ball — for correcting a mis-tap."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err
        try:
            summary = cricket.undo_last_ball(match)
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


class MatchCricketEndInningsView(_MatchCricketBaseView):
    """Manually ends the CURRENT innings — e.g. once the scheduled overs
    are done — without starting the next one. For innings 1 this locks in
    the target. The scorer must explicitly follow up with "Start 2nd
    Innings" (MatchCricketNextInningsView); nothing here starts it."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err
        try:
            summary = cricket.end_innings(match)
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


class MatchCricketNextInningsView(_MatchCricketBaseView):
    """Starts the second innings, now that the 1st has been explicitly
    ended (see MatchCricketEndInningsView) — never automatic."""

    def post(self, request, pk):
        match, err = self.get_match(request, pk)
        if err:
            return err

        data = request.data
        try:
            first = (match.scorecard or {}).get('innings', {}).get('1')
            if not first:
                raise ValueError('Start the first innings before starting the second.')
            striker, non_striker, bowler = _validate_lineup(match, first['bowling_team'], data)
            summary = cricket.start_next_innings(
                match,
                striker.id,
                striker.user.full_name,
                non_striker.id,
                non_striker.user.full_name,
                bowler.id,
                bowler.user.full_name,
            )
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(MatchSerializer(match, context={'request': request}).data | {'cricket': summary})


class MatchCompleteView(APIView):
    """Marks a match Completed — it drops off the live Match Schedule and
    moves into Past Rankings. Also finalizes each team's win/loss record
    from the final score, if one was recorded."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            match = Match.objects.select_related('event', 'team_a', 'team_b').get(pk=pk)
        except Match.DoesNotExist:
            return Response({'detail': 'Match not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _is_match_authorized(request.user, match):
            raise PermissionDenied('Only the event admin, umpire, or score card mentor can complete this match.')

        if match.status not in (Match.STATUS_LIVE, Match.STATUS_SCHEDULED):
            return Response({'detail': f'This match is already {match.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        # Optional final score can be sent along with the completion call
        # (used when scoring manually, without the ball-by-ball flow).
        for field in ('team_a_score', 'team_b_score'):
            if field in request.data and request.data.get(field) not in (None, ''):
                try:
                    setattr(match, field, int(request.data.get(field)))
                except (TypeError, ValueError):
                    return Response({'detail': f'{field} must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)

        # If ball-by-ball cricket scoring was used, derive the winner and
        # final totals from the scorecard instead of trusting whatever was
        # last typed into team_a_score/team_b_score.
        cricket_winner_id = None
        if (match.scorecard or {}).get('innings'):
            cricket_winner_id, _result_text = cricket.finalize_result(match)

        with transaction.atomic():
            self._finish(match, cricket_winner_id)

        for leader in (match.team_a.team_leader, match.team_b.team_leader):
            notify(
                leader, Notification.TYPE_EVENT_CHALLENGE_APPROVED,
                'Match completed',
                f'{match.team_a.name} vs {match.team_b.name} in {match.event.name} has finished and moved to Past Rankings.',
            )

        return Response(MatchSerializer(match, context={'request': request}).data)

    def _finish(self, match, cricket_winner_id):
        match.status = Match.STATUS_COMPLETED
        match.save(update_fields=['status', 'team_a_score', 'team_b_score', 'scorecard'])

        # Finalize win/loss records.
        if cricket_winner_id is not None:
            winner = match.team_a if cricket_winner_id == match.team_a_id else match.team_b
            loser = match.team_b if winner is match.team_a else match.team_a
            winner.wins += 1
            winner.save(update_fields=['wins'])
            loser.losses += 1
            loser.save(update_fields=['losses'])
        elif match.team_a_score is not None and match.team_b_score is not None:
            if match.team_a_score > match.team_b_score:
                winner, loser = match.team_a, match.team_b
            elif match.team_b_score > match.team_a_score:
                winner, loser = match.team_b, match.team_a
            else:
                winner, loser = None, None

            if winner is not None:
                winner.wins += 1
                winner.save(update_fields=['wins'])
                loser.losses += 1
                loser.save(update_fields=['losses'])

        # Cricket ladder: award points + promote (no-op for other matches).
        ladder.apply_match_result(match)
