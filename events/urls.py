from django.urls import path
from . import views
from . import views_stats

urlpatterns = [
    # ── Events ─────────────────────────────────────────────────────────────
    # Frontend config endpoint. Keep the legacy nested route below as an alias
    # so existing clients/bookmarks continue to work.
    path('config/',                              views.EventsConfigView.as_view()),
    path('events/config/',                       views.EventsConfigView.as_view()),
    path('events/',                              views.EventListCreateView.as_view()),
    path('events/<int:pk>/',                     views.EventDetailView.as_view()),
    path('events/<int:pk>/close_registration/',  views.CloseEventRegistrationView.as_view()),
    path('events/<int:pk>/available_users/',     views.EventAvailableUsersView.as_view()),
    path('events/<int:pk>/leaderboard/',         views.EventLeaderboardView.as_view()),
    path('events/<int:pk>/points_table/',        views.EventPointsTableView.as_view()),
    path('events/<int:pk>/advance_semifinal/',   views.EventAdvanceToSemiFinalView.as_view()),
    path('events/<int:pk>/advance_final/',       views.EventAdvanceToFinalView.as_view()),

    # ── Tournaments ───────────────────────────────────────────────────────
    path('tournament-series/',          views.TournamentSeriesListCreateView.as_view()),
    path('tournament-series/<int:pk>/', views.TournamentSeriesDetailView.as_view()),
    # Cricket points ladder (Village -> Taluk -> Revenue Division -> District -> Zone -> State).
    path('tournament-series/<int:pk>/ladder/', views.LadderOverviewView.as_view()),
    path('tournament-series/<int:pk>/ladder/standings/', views.LadderStandingsView.as_view()),
    path('tournament-series/<int:pk>/best-players/', views_stats.BestPlayersView.as_view()),
    path('tournament-series/<int:pk>/best-players/<int:player_id>/', views_stats.PlayerCardView.as_view()),
    path('teams/<int:pk>/history/', views_stats.TeamHistoryView.as_view()),
    path('tournament-series/<int:pk>/ladder/entry/', views.LadderEntryView.as_view()),
    path('tournament-series/<int:pk>/ladder/area/', views.LadderAreaView.as_view()),
    path('tournament-series/<int:pk>/ladder/places/', views.LadderPlacesView.as_view()),
    path('tournament-series/<int:pk>/ladder/challenges/', views.LadderChallengesView.as_view()),
    path('tournament-series/<int:pk>/ladder/recalculate/', views.LadderRecalculateView.as_view()),
    path('tournament-structure/', views_stats.TournamentStructureView.as_view()),
    path('tournament-series/scopes/', views.LadderScopesView.as_view()),
    path('teams/<int:pk>/ladder-tournaments/', views.TeamLadderTournamentsView.as_view()),
    path('tournament-series/<int:pk>/registrations/', views.LadderRegistrationsView.as_view()),
    path('tournament-series/<int:pk>/registrations/<int:reg_id>/review/', views.LadderRegistrationReviewView.as_view()),
    path('tournament-series/<int:pk>/ladder/matches/create/', views.LadderMatchCreateView.as_view()),
    path('tournament-series/<int:pk>/join/', views.LadderJoinView.as_view()),
    path('tournament-series/<int:pk>/top-four/', views.LadderTopFourView.as_view()),
    path('tournament-series/<int:pk>/finalize/', views.TournamentSeriesFinalizeView.as_view()),
    # Admin: top up a tournament with more empty "Match N" slots.
    path('tournament-series/<int:pk>/add_matches/', views.TournamentSeriesAddMatchesView.as_view()),
    path('tournaments/',            views.TournamentListCreateView.as_view()),
    path('tournaments/<int:pk>/',   views.TournamentDetailView.as_view()),
    # Initial Match only — a team leader registers their team directly for
    # a tournament (T22, T20, ...). No challenge/approval step.
    path('tournaments/<int:pk>/register_team/', views.TournamentRegisterTeamView.as_view()),
    path('tournaments/<int:pk>/leave_team/', views.TournamentLeaveTeamView.as_view()),

    # ── Matches ───────────────────────────────────────────────────────────
    path('matches/',                views.MatchListView.as_view()),
    path('matches/<int:pk>/',       views.MatchDetailView.as_view()),
    path('matches/<int:pk>/go_live/',      views.MatchGoLiveView.as_view()),
    path('matches/<int:pk>/update_score/', views.MatchUpdateScoreView.as_view()),
    path('matches/<int:pk>/complete/',     views.MatchCompleteView.as_view()),
    # Ball-by-ball cricket scoring — see events/cricket.py.
    path('matches/<int:pk>/cricket/init/',         views.MatchCricketInitView.as_view()),
    path('matches/<int:pk>/cricket/ball/',         views.MatchCricketBallView.as_view()),
    path('matches/<int:pk>/cricket/edit_ball/',    views.MatchCricketEditBallView.as_view()),
    path('matches/<int:pk>/cricket/undo/',         views.MatchCricketUndoView.as_view()),
    path('matches/<int:pk>/cricket/end_innings/',  views.MatchCricketEndInningsView.as_view()),
    path('matches/<int:pk>/cricket/next_innings/', views.MatchCricketNextInningsView.as_view()),

    # ── Teams ──────────────────────────────────────────────────────────────
    path('teams/',                    views.TeamListCreateView.as_view()),
    path('teams/<int:pk>/',           views.TeamDetailView.as_view()),
    path('teams/<int:pk>/members/',   views.TeamMembersView.as_view()),
    path('teams/<int:pk>/add_members/',   views.TeamAddMembersView.as_view()),
    path('teams/<int:pk>/remove_member/', views.TeamRemoveMemberView.as_view()),
    path('teams/<int:pk>/complete-registration/', views.TeamCompleteRegistrationView.as_view()),
    path('teams/<int:pk>/members/<int:member_id>/set_position/', views.TeamSetMemberPositionView.as_view()),
    path('teams/<int:pk>/members/<int:member_id>/accept_invite/', views.TeamMemberAcceptInviteView.as_view()),
    path('teams/<int:pk>/members/<int:member_id>/decline_invite/', views.TeamMemberDeclineInviteView.as_view()),
    path('my-team-invites/', views.MyTeamInvitesView.as_view()),

    # ── Challenge requests ────────────────────────────────────────────────
    path('challenge-requests/',                 views.ChallengeRequestListCreateView.as_view()),
    path('challenge-requests/<int:pk>/',        views.ChallengeRequestDetailView.as_view()),
    path('challenge-requests/<int:pk>/accept/', views.ChallengeOpponentAcceptView.as_view()),
    path('challenge-requests/<int:pk>/decline/', views.ChallengeOpponentDeclineView.as_view()),
    path('challenge-requests/<int:pk>/approve/', views.ChallengeApproveView.as_view()),
    path('challenge-requests/<int:pk>/reject/',  views.ChallengeRejectView.as_view()),
    path('challenge-requests/<int:pk>/withdraw/', views.ChallengeWithdrawView.as_view()),
    # After the opponent rejects the nominated umpire, the challenger picks
    # another and resends to the same opponent (single-umpire flow).
    path('challenge-requests/<int:pk>/resend/', views.ChallengeResendView.as_view()),
]