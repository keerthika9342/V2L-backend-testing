"""Best Players and Team History endpoints (kept apart from the big views.py).  Figures are computed from the
completed matches' ball-by-ball scorecards - see player_stats.py and team_history.py."""
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Team
from .views import _get_ladder_series


class BestPlayersView(APIView):
    """Best Batsman / Bowler / All-Rounder, Most Runs, Most Wickets and Player of the Tournament across all four
    levels of the series' championship, from completed matches' ball-by-ball scorecards.  ``?level=village``
    narrows to one level, ``?pool=<tournament id>`` to one points table, ``?top=5`` limits each list."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from . import player_stats
        series, err = _get_ladder_series(pk)
        if err:
            return err
        level = request.query_params.get('level') or None
        if level in ('all', ''):
            level = None
        if level and level not in player_stats.LEVELS:
            return Response({'detail': f'level must be one of: all, {", ".join(player_stats.LEVELS)}.'}, status=400)
        try:
            top = max(1, min(int(request.query_params.get('top', 10)), 50))
        except ValueError:
            top = 10
        pool = request.query_params.get('pool')
        try:
            pool = int(pool) if pool not in (None, '') else None
        except ValueError:
            return Response({'detail': 'pool must be a number.'}, status=400)
        if pool is not None and pool not in set(player_stats.series_scope(series)):
            return Response({'detail': 'That tournament is not part of this championship.'}, status=404)
        return Response(player_stats.best_players_for_series(series, level, top, pool))


class PlayerCardView(APIView):
    """One player's batting and bowling figures, per level (opened from the Best Players lists)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk, player_id):
        from . import player_stats
        series, err = _get_ladder_series(pk)
        if err:
            return err
        card = player_stats.player_card(series, player_id)
        if card is None:
            return Response({'detail': 'No completed-match statistics for this player yet.'}, status=404)
        return Response(card)


class TeamHistoryView(APIView):
    """A team's complete history: matches, wins/losses, win %, runs, average and highest score, tournament journey
    and achievements, squad figures and recent results - all from the real match records."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from . import team_history
        try:
            team = Team.objects.select_related('team_leader__area__village__taluk__revenue_division__district').get(pk=pk)
        except Team.DoesNotExist:
            return Response({'detail': 'Team not found.', 'code': 'team_not_found'}, status=404)
        try:
            return Response(team_history.team_history(team))
        except Exception:
            import logging
            logging.getLogger(__name__).exception('team history failed for team %s', pk)
            return Response({'detail': 'This team\'s history could not be built. Please try again.'}, status=500)


class TournamentStructureView(APIView):
    """District -> Revenue Divisions -> Taluks -> Villages, the Village -> Taluk -> Revenue Division -> District flow
    and the live state (teams, matches, closed, qualified teams) of every tournament in it."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from . import tournament_structure
        try:
            event = int(request.query_params['event']) if request.query_params.get('event') else None
        except ValueError:
            return Response({'detail': 'event must be a number.'}, status=400)
        raw_district = request.query_params.get('district')
        if raw_district is None:
            return Response(tournament_structure.structure(event))
        from geo.models import District
        try:
            district_id = int(raw_district)
            if not 0 < district_id <= 9223372036854775807:
                raise ValueError
        except ValueError:
            return Response({'detail': 'district must be a positive numeric ID.'}, status=400)
        try:
            return Response(tournament_structure.structure(event, district_id))
        except District.DoesNotExist:
            return Response({'detail': 'District not found.'}, status=404)
