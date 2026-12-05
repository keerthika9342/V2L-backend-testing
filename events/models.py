import datetime

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


# Every team — regardless of sport — must register exactly 17 members:
# 11 Players + 4 Substitutes + 1 Umpire + 1 Score Card Mentor.
# MUST stay in sync with SPORT_META.teamSize in the frontend
# (src/pages/games/sportMeta.ts). Note: this Django app is still called
# "events" (URLs stay /api/events/..., table names stay events_event —
# renaming it would mean a risky app-label/table migration and would
# break the ChallengeRequest FK in notifications/models.py). The
# frontend's user-facing name for this feature is "Games".
TEAM_SIZE_MAP = {
    'Cricket': 17,
    'Football': 17,
    'Volleyball': 17,
    'Basketball': 17,
    'Badminton': 17,
    'Tennis': 17,
}

DEFAULT_TEAM_SIZE = 17

# A Tournament (TournamentSeries) holds a set of 1-vs-1 match slots that the
# admin can create up front ("8 or 10 matches" — optional, 0 is allowed and
# more can be added later). Safety cap on the total slots per tournament.
MAX_MATCHES_PER_TOURNAMENT = 50

# Team Challenge squad composition: every team must have exactly 11 Players,
# 4 Substitutes, 1 Umpire, and 1 Score Card Mentor (17 total). Fixed
# regardless of sport. All 17 are TeamMember rows and each must individually
# Accept their invite — nothing is auto-accepted.
REQUIRED_PLAYERS = 11
REQUIRED_SUBSTITUTES = 4
REQUIRED_UMPIRES = 1
REQUIRED_MENTORS = 1


class Event(models.Model):
    """A sports tournament / event that teams can register for."""

    EVENT_TYPE_CHOICES = [(k, k) for k in TEAM_SIZE_MAP.keys()]

    STATUS_DRAFT     = 'draft'
    STATUS_OPEN      = 'open'
    STATUS_CLOSED    = 'closed'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'

    STATUS_CHOICES = [
        (STATUS_DRAFT,     'Draft'),
        (STATUS_OPEN,      'Open'),
        (STATUS_CLOSED,    'Closed'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    name        = models.CharField(max_length=200)
    # No longer restricted to EVENT_TYPE_CHOICES — the "Sport" field on the
    # create form is free text, so any sport name typed by the admin is
    # accepted. TEAM_SIZE_MAP below still supplies a sensible squad size for
    # known sports, and falls back to DEFAULT_TEAM_SIZE for anything else.
    event_type  = models.CharField(max_length=50)
    event_date  = models.DateField()
    event_time  = models.TimeField()
    venue       = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    registration_start_date = models.DateField()
    registration_end_date   = models.DateField()
    max_teams   = models.PositiveIntegerField(default=10)
    max_participants = models.PositiveIntegerField(null=True, blank=True)

    banner = models.ImageField(upload_to='event_banners/', null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)

    created_by = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='events_created'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Sorted by creation time, not event_date — since the Create Event
        # form no longer asks for a real date (it's auto-filled with
        # "today" behind the scenes), sorting by it produced a confusing,
        # inconsistent order. Newest-created events now always show first.
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.event_type})"

    @property
    def max_members(self):
        """Required squad size for this sport."""
        return TEAM_SIZE_MAP.get(self.event_type, DEFAULT_TEAM_SIZE)


class Team(models.Model):
    """A team registered by a leader for a given event."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='teams')
    name  = models.CharField(max_length=150)
    logo  = models.ImageField(upload_to='team_logos/', null=True, blank=True)
    description = models.TextField(blank=True)

    team_leader = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='teams_led'
    )
    contact_number = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)

    # Team Manager is OPTIONAL. Village teams often have no separate manager; when these stay blank the
    # Team Leader is the Team Manager (see `manager_info`).
    manager_name = models.CharField(max_length=150, blank=True)
    manager_mobile = models.CharField(max_length=20, blank=True)
    manager_email = models.EmailField(blank=True)

    # Registration lifecycle. A new team is INCOMPLETE until its leader has added the full squad
    # (11 Players + 4 Substitutes) AND submitted the registration; only then is it REGISTERED.
    # Incomplete teams are never approved / eligible / qualified for anything.
    REG_INCOMPLETE = 'incomplete'
    REG_REGISTERED = 'registered'
    REG_CHOICES = [(REG_INCOMPLETE, 'Incomplete'), (REG_REGISTERED, 'Registered')]
    registration_status = models.CharField(max_length=12, choices=REG_CHOICES, default=REG_INCOMPLETE, db_index=True)
    registered_at = models.DateTimeField(null=True, blank=True)

    wins = models.PositiveIntegerField(default=0)
    losses = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = ('event', 'name')

    def __str__(self):
        return f"{self.name} — {self.event.name}"

    @property
    def has_separate_manager(self):
        return bool((self.manager_name or '').strip())

    @property
    def manager_info(self):
        """The Team Manager: the separate manager when one was added, otherwise the Team Leader."""
        if self.has_separate_manager:
            return {'name': self.manager_name.strip(), 'mobile': self.manager_mobile, 'email': self.manager_email,
                    'is_team_leader': False}
        leader = self.team_leader
        return {'name': leader.full_name, 'mobile': self.contact_number or getattr(leader, 'mobile', '') or '',
                'email': self.email or leader.email, 'is_team_leader': True}

    # ── Registration (11 Players + 4 Substitutes = 15, then submit) ──────────
    @property
    def is_registered(self):
        return self.registration_status == self.REG_REGISTERED

    @property
    def squad_players_added(self):
        """Player slots filled (leader included). Invites count the moment they are sent."""
        return self.members.filter(member_type=TeamMember.TYPE_PLAYER).count()

    @property
    def squad_substitutes_added(self):
        return self.members.filter(member_type=TeamMember.TYPE_SUBSTITUTE).count()

    @property
    def squad_members_added(self):
        return min(self.squad_players_added, REQUIRED_PLAYERS) + min(self.squad_substitutes_added, REQUIRED_SUBSTITUTES)

    @property
    def squad_complete(self):
        return self.squad_players_added >= REQUIRED_PLAYERS and self.squad_substitutes_added >= REQUIRED_SUBSTITUTES

    @property
    def registration_missing(self):
        return {
            'players': max(REQUIRED_PLAYERS - self.squad_players_added, 0),
            'substitutes': max(REQUIRED_SUBSTITUTES - self.squad_substitutes_added, 0),
        }

    def registration_block_reason(self):
        """None when the team may take part in tournaments, else a human-readable reason."""
        if self.is_registered:
            return None
        miss = self.registration_missing
        if miss['players'] or miss['substitutes']:
            return (f'Registration is incomplete: add {miss["players"]} more player(s) and '
                    f'{miss["substitutes"]} more substitute(s), then submit the registration.')
        return 'Registration is incomplete: submit the registration to finish.'

    def complete_registration(self):
        """Mark the team registered. Raises ValueError (with the reason) unless all 15 are added."""
        if self.is_registered:
            return self
        if not self.squad_complete:
            raise ValueError(self.registration_block_reason())
        self.registration_status = self.REG_REGISTERED
        self.registered_at = timezone.now()
        self.save(update_fields=['registration_status', 'registered_at'])
        return self

    def reopen_registration_if_squad_broken(self):
        """After a member is removed: a registered team that is no longer 11+4 goes back to Incomplete,
        unless it is already part of a tournament (then it stays registered so the competition is not disturbed)."""
        if not self.is_registered or self.squad_complete:
            return False
        in_competition = (
            self.ladder_entries.exists()
            or TournamentTeamRegistration.objects.filter(team=self).exists()
            or Match.objects.filter(models.Q(team_a=self) | models.Q(team_b=self)).exists()
        )
        if in_competition:
            return False
        self.registration_status = self.REG_INCOMPLETE
        self.registered_at = None
        self.save(update_fields=['registration_status', 'registered_at'])
        return True

    @property
    def matches_played(self):
        return self.wins + self.losses

    @property
    def max_members(self):
        return self.event.max_members

    @property
    def current_members(self):
        """Count of members who have ACCEPTED their invite (leader included).
        Pending invites don't count until the invitee approves."""
        return self.members.filter(status=TeamMember.STATUS_ACCEPTED).count()

    @property
    def pending_members(self):
        """Invites sent but not yet accepted/declined by the invitee."""
        return self.members.filter(status=TeamMember.STATUS_PENDING).count()

    @property
    def current_players(self):
        """ACCEPTED members with member_type=PLAYER."""
        return self.members.filter(
            status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_PLAYER
        ).count()

    @property
    def current_substitutes(self):
        """ACCEPTED members with member_type=SUBSTITUTE."""
        return self.members.filter(
            status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_SUBSTITUTE
        ).count()

    @property
    def current_umpires(self):
        """ACCEPTED members with member_type=UMPIRE."""
        return self.members.filter(
            status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_UMPIRE
        ).count()

    @property
    def current_mentors(self):
        """ACCEPTED members with member_type=MENTOR (Score Card Mentor)."""
        return self.members.filter(
            status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_MENTOR
        ).count()

    @property
    def accepted_umpire(self):
        """The team's single accepted Umpire TeamMember row, if any."""
        return self.members.filter(status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_UMPIRE).first()

    @property
    def accepted_mentor(self):
        """The team's single accepted Score Card Mentor TeamMember row, if any."""
        return self.members.filter(status=TeamMember.STATUS_ACCEPTED, member_type=TeamMember.TYPE_MENTOR).first()

    @property
    def is_full(self):
        """True once the roster has EXACTLY the required composition:
        11 accepted Players + 4 accepted Substitutes + 1 accepted Umpire +
        1 accepted Score Card Mentor = 17 accepted members. Every one of
        the 17 must individually Accept their own invite — nothing here is
        ever auto-accepted. This is the real, truthful squad-completeness
        state, always shown as-is in the UI (e.g. "12/17")."""
        return (
            self.current_players >= REQUIRED_PLAYERS
            and self.current_substitutes >= REQUIRED_SUBSTITUTES
            and self.current_umpires >= REQUIRED_UMPIRES
            and self.current_mentors >= REQUIRED_MENTORS
        )

    @property
    def can_challenge(self):
        """Whether this team is currently eligible to send/receive a
        challenge. Production requires the complete 17-member squad. In
        DEVELOPMENT_MODE, one accepted Player is enough so the challenge
        workflow can be tested without creating the full roster.

        `is_full` remains the truthful full-squad state and is never relaxed.
        """
        if not self.is_registered:
            return False  # an incomplete registration is never eligible
        if settings.DEVELOPMENT_MODE:
            return self.current_players >= 1
        return self.is_full

    # ── "One match per team" is judged PER TOURNAMENT ────────────────────
    # Every tournament (TournamentSeries) is its own competition: a team that
    # joined or got matched in "Demo" is final THERE, but is still free to
    # join a match in any other tournament. `series_id=None` means "not in
    # any tournament" (legacy fixtures). The `_ALL` default keeps the old
    # tournament-blind behaviour for callers that don't pass a scope.
    _ALL = object()

    def _challenges(self, series_id=_ALL):
        qs = ChallengeRequest.objects.filter(Q(challenger_team=self) | Q(opponent_team=self))
        if series_id is not Team._ALL:
            qs = qs.filter(tournament__series_id=series_id)
        return qs

    def is_matched_in(self, series_id=_ALL):
        """True once one of this team's challenges (in that tournament) has
        been fully approved — the team is locked into that match."""
        return self._challenges(series_id).filter(status=ChallengeRequest.STATUS_APPROVED).exists()

    def has_active_challenge_in(self, series_id=_ALL):
        """True while a challenge (in that tournament) involving this team is
        still pending."""
        live_q = Q(status=ChallengeRequest.STATUS_PENDING) & ~Q(opponent_status=ChallengeRequest.OPPONENT_DECLINED)
        return self._challenges(series_id).filter(live_q).exists()

    def slot_in(self, series_id=_ALL):
        """The match slot this team has joined in that tournament, if any."""
        qs = Tournament.objects.filter(Q(team_a=self) | Q(team_b=self))
        if series_id is not Team._ALL:
            qs = qs.filter(series_id=series_id)
        return qs.first()

    @property
    def is_matched(self):
        """True once one of this team's challenges has been fully approved
        (opponent accepted + admin approved) — the team is locked into that
        match and drops out of everyone else's Available Teams list."""
        return self.is_matched_in()

    @property
    def has_active_challenge(self):
        """True while a challenge involving this team is still "live" — sent
        and not yet declined/rejected, and not yet resulted in a match. A
        team in this state can't send or receive another challenge."""
        return self.has_active_challenge_in()


class TeamSponsor(models.Model):
    """A sponsor of a team.  Sponsorship is not compulsory: a team may have zero, one or many of these."""

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='sponsors')
    name = models.CharField(max_length=150)
    contact_person = models.CharField(max_length=150, blank=True)
    contact_number = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.name} - {self.team.name}'


class TeamMember(models.Model):
    """
    A user who is part of a team's squad (leader included).

    Membership requires the invited user's approval: when a team leader adds
    someone, the row is created with status=PENDING and the user gets a
    notification to accept or decline. Only ACCEPTED members count toward
    the squad size — the team is only considered "complete" (and eligible to
    challenge other teams) once enough members have accepted to fill the
    roster. The team leader's own membership (added at team-creation time)
    is accepted immediately, since it needs no self-approval.
    """

    STATUS_PENDING  = 'pending'
    STATUS_ACCEPTED = 'accepted'

    STATUS_CHOICES = [
        (STATUS_PENDING,  'Pending'),
        (STATUS_ACCEPTED, 'Accepted'),
    ]

    # Every squad member fills one of 4 roles: Player (11), Substitute (4),
    # Umpire (1), or Score Card Mentor (1) — 17 total. Chosen by the leader
    # at add-time.
    TYPE_PLAYER     = 'player'
    TYPE_SUBSTITUTE = 'substitute'
    TYPE_UMPIRE     = 'umpire'
    TYPE_MENTOR     = 'mentor'

    TYPE_CHOICES = [
        (TYPE_PLAYER,     'Player'),
        (TYPE_SUBSTITUTE, 'Substitute'),
        (TYPE_UMPIRE,     'Umpire'),
        (TYPE_MENTOR,     'Score Card Mentor'),
    ]

    # Only three playing roles are allowed, for every sport, per the Team
    # Challenge spec. Required at add-time for Players/Substitutes only —
    # Umpire and Score Card Mentor have no playing position, so `position`
    # stays blank for them (see TeamAddMembersView).
    POSITION_BATSMAN     = 'Batsman'
    POSITION_BOWLER      = 'Bowler'
    POSITION_ALL_ROUNDER = 'All-Rounder'

    POSITION_CHOICES = [
        (POSITION_BATSMAN,     'Batsman'),
        (POSITION_BOWLER,      'Bowler'),
        (POSITION_ALL_ROUNDER, 'All-Rounder'),
    ]

    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='members')
    user = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='team_memberships'
    )
    member_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_PLAYER)
    # Restricted to Batsman / Bowler / All-Rounder for Players/Substitutes,
    # required at add-time (see TeamAddMembersView); left blank for
    # Umpire / Score Card Mentor.
    position = models.CharField(max_length=50, choices=POSITION_CHOICES, blank=True)
    # Optional cricket player display metadata. Kept on the existing TeamMember
    # record so Live Score never creates or maintains a second player list.
    player_photo = models.ImageField(upload_to='team_players/', null=True, blank=True)
    player_number = models.CharField(max_length=20, blank=True, default='')

    # Defaults to ACCEPTED so existing call sites (team-creation leader slot,
    # management/seed commands) keep working unchanged. The one place that
    # explicitly asks for approval is TeamAddMembersView, which sets this to
    # PENDING on purpose when a leader invites someone new.
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACCEPTED)
    responded_at = models.DateTimeField(null=True, blank=True)

    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('team', 'user')
        ordering = ['joined_at']

    def __str__(self):
        return f"{self.user.full_name} — {self.team.name} ({self.status})"


# Tournament stage — shared by Tournament (the fixture admins schedule)
# and Match (the actual game), so a match can be attributed to the same
# round its tournament belongs to. Kept as module-level constants so both
# models reference the exact same choice list rather than duplicating it.
STAGE_INITIAL = 'initial_match'
STAGE_SEMI    = 'semi_final'
STAGE_FINAL   = 'final'
STAGE_CHOICES = [
    (STAGE_INITIAL, 'Initial Match'),
    (STAGE_SEMI,    'Semi Final'),
    (STAGE_FINAL,   'Final'),
]


class Match(models.Model):
    """
    A scheduled match between two teams, auto-created the moment an admin
    gives final approval to a ChallengeRequest. Defaults its date/time/venue
    from the parent Event, and can be updated later (e.g. by an admin) as
    the match progresses.
    """
    STATUS_SCHEDULED = 'scheduled'
    STATUS_LIVE      = 'live'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'

    STATUS_CHOICES = [
        (STATUS_SCHEDULED, 'Scheduled'),
        (STATUS_LIVE,      'Live'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='matches')
    challenge = models.OneToOneField(
        'ChallengeRequest', on_delete=models.SET_NULL, null=True, blank=True, related_name='match'
    )
    # Which round this match belongs to — defaults to Initial Match (the
    # league stage). Admins move a match to Semi Final / Final by editing
    # it once the Initial Match points table has decided who qualifies;
    # nothing does this automatically.
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default=STAGE_INITIAL)
    # Which specific Tournament fixture this match belongs to, if the
    # challenge that created it named one (see ChallengeRequest.tournament)
    # — optional, so matches created the old way (no fixture picked) still
    # work fine with this left blank.
    tournament = models.ForeignKey(
        'Tournament', on_delete=models.SET_NULL, null=True, blank=True, related_name='matches'
    )
    # Which Tournament Series this match belongs to — set directly here
    # (not just inferred via tournament.series) because Semi Final/Final
    # matches are auto-assigned straight from results and never get a
    # Tournament fixture of their own, so there'd be nothing to infer it
    # from otherwise. Initial Match matches get this copied from their
    # tournament fixture's series at creation time.
    series = models.ForeignKey(
        'TournamentSeries', on_delete=models.SET_NULL, null=True, blank=True, related_name='matches'
    )
    team_a = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='matches_as_team_a')
    team_b = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='matches_as_team_b')

    date = models.DateField()
    time = models.TimeField()
    venue = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_SCHEDULED)

    team_a_score = models.PositiveIntegerField(null=True, blank=True)
    team_b_score = models.PositiveIntegerField(null=True, blank=True)

    # Ball-by-ball cricket scorecard — see events/cricket.py for the shape
    # and all derived stats (overs, run rate, batsman/bowler figures,
    # target/required run rate, winner). Empty dict until the scorer starts
    # cricket scoring on this match; other sports simply never populate it
    # and keep using team_a_score/team_b_score + the manual update/complete
    # endpoints as before.
    scorecard = models.JSONField(default=dict, blank=True)

    # Cricket ladder bookkeeping: which ladder level this match was played at
    # (blank for every other sport / legacy match), the points each team was
    # given, and a stamp that makes awarding points idempotent.
    ladder_level = models.CharField(max_length=30, blank=True, default='')
    ladder_upset = models.BooleanField(default=False)
    ladder_points = models.JSONField(default=dict, blank=True)
    ladder_processed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'time']

    def __str__(self):
        return f"{self.team_a.name} vs {self.team_b.name} — {self.date}"


class ChallengeRequest(models.Model):
    """
    A challenge sent by one team's leader to another team in the same event.

    Single-umpire flow:
      1. Challenger picks ONE umpire from their own accepted squad and sends
         the challenge -> opponent team leader is notified with the
         challenger's name and their chosen umpire.
      2. Opponent leader Accepts (implicitly confirms that umpire -> Match
         is scheduled immediately) or Rejects with a required reason.
      3. On rejection, the challenger picks a DIFFERENT umpire from their
         squad and resends to the SAME opponent (see `resend`/
         ChallengeResendView) — opponent_status resets to pending and the
         opponent is notified again. This repeats until the opponent
         accepts; the challenger is never auto-freed to challenge someone
         else after a plain rejection in this flow.
    """

    OPPONENT_PENDING  = 'pending'
    OPPONENT_ACCEPTED = 'accepted'
    OPPONENT_DECLINED = 'declined'

    OPPONENT_STATUS_CHOICES = [
        (OPPONENT_PENDING,  'Pending'),
        (OPPONENT_ACCEPTED, 'Accepted'),
        (OPPONENT_DECLINED, 'Declined'),
    ]

    STATUS_PENDING  = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING,  'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    challenger_team = models.ForeignKey(
        Team, on_delete=models.CASCADE, related_name='challenges_sent'
    )
    opponent_team = models.ForeignKey(
        Team, on_delete=models.CASCADE, related_name='challenges_received'
    )
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='challenge_requests')
    # Which specific Tournament fixture this challenge is for — e.g. when
    # Initial Match has several fixtures (Demo1, Demo2, ...), the
    # challenger picks one. Optional: a challenge with no tournament still
    # works exactly as before, defaulting to the Initial Match stage with
    # no specific fixture attached.
    tournament = models.ForeignKey(
        'Tournament', on_delete=models.SET_NULL, null=True, blank=True, related_name='challenge_requests'
    )

    team_leader = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='challenge_requests_made'
    )

    # The challenger team's designated Umpire (a fixed roster role now,
    # see TeamMember.TYPE_UMPIRE) at the moment the challenge was
    # (re)sent — snapshotted here so the opponent always sees exactly who
    # they're being asked to accept, even if the roster's umpire changes
    # later. Auto-derived server-side from the team's accepted Umpire
    # member; never supplied by the client. Shown to the opponent alongside
    # the challenger's name. No per-umpire accept/reject step — the
    # opponent's Accept of the whole challenge is what confirms the umpire.
    challenger_umpire = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='umpired_challenges_as_challenger',
    )
    # Same idea for the challenger team's Score Card Mentor — informational
    # only, shown to the opponent alongside the umpire.
    challenger_mentor = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='mentored_challenges_as_challenger',
    )
    # Legacy columns from an earlier two-umpire design — kept (nullable, so
    # no destructive migration is needed) but unused by the current flow.
    challenger_umpire_status = models.CharField(
        max_length=20,
        choices=[('pending', 'Pending'), ('accepted', 'Accepted'), ('rejected', 'Rejected')],
        default='pending',
    )
    opponent_umpire = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='umpired_challenges_as_opponent',
    )
    opponent_umpire_status = models.CharField(
        max_length=20,
        choices=[('pending', 'Pending'), ('accepted', 'Accepted'), ('rejected', 'Rejected')],
        default='pending',
    )

    request_time = models.DateTimeField(auto_now_add=True)

    # The opponent leader's response. A DECLINED response is not terminal in
    # this flow — the challenger can pick another umpire and resend, which
    # resets this back to PENDING (see ChallengeResendView).
    opponent_status = models.CharField(max_length=20, choices=OPPONENT_STATUS_CHOICES, default=OPPONENT_PENDING)
    opponent_responded_at = models.DateTimeField(null=True, blank=True)
    # Set whenever the opponent rejects — shown back to the challenger so
    # they know why, then cleared on resend.
    rejection_reason = models.TextField(blank=True)

    # Overall outcome. Becomes APPROVED the moment the opponent accepts
    # (which also creates the Match) — there's no separate admin stage in
    # this flow.
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    message    = models.TextField(blank=True)
    admin_note = models.TextField(blank=True)

    decided_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='challenges_decided'
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    # ── Cricket ladder challenge data (blank / null for every other sport) ──
    ladder_series = models.ForeignKey(
        'TournamentSeries', on_delete=models.SET_NULL, null=True, blank=True, related_name='ladder_challenges'
    )
    ladder_level = models.CharField(max_length=30, blank=True, default='')
    # Ranks inside the shared pool when the challenge was sent / accepted.
    challenger_rank = models.PositiveSmallIntegerField(null=True, blank=True)
    opponent_rank = models.PositiveSmallIntegerField(null=True, blank=True)
    # A team from outside the top four challenging a top-four team needs a ticket.
    ticket_required = models.BooleanField(default=False)
    ticket_consumed = models.BooleanField(default=False)
    expires_at = models.DateTimeField(null=True, blank=True)
    # accepted | declined | withdrawn | expired | cancelled | promoted
    closed_reason = models.CharField(max_length=20, blank=True, default='')
    venue = models.CharField(max_length=255, blank=True, default='')
    proposed_date = models.DateField(null=True, blank=True)
    proposed_time = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ['-request_time']

    def __str__(self):
        return f"{self.challenger_team.name} vs {self.opponent_team.name} — {self.status}"

    @property
    def ready_to_schedule(self):
        """Everything required before the Match can be created: the
        opponent team accepted the challenge (which, in this single-umpire
        flow, doubles as confirming the nominated umpire)."""
        return self.opponent_status == self.OPPONENT_ACCEPTED


# Tamil Nadu hierarchical cricket competition levels. These are separate
# from Match.stage (Initial/Semi/Final), which still describes the round
# inside one tournament level. Existing series may keep hierarchy_level blank.
CRICKET_LEVEL_VILLAGE = 'village'
CRICKET_LEVEL_TALUK = 'taluk'
CRICKET_LEVEL_REVENUE_DIVISION = 'revenue_division'
CRICKET_LEVEL_DISTRICT = 'district'
CRICKET_LEVEL_ZONE = 'zone'
CRICKET_LEVEL_STATE = 'state'
CRICKET_LEVEL_CHOICES = [
    (CRICKET_LEVEL_VILLAGE, 'Village Level'),
    (CRICKET_LEVEL_TALUK, 'Taluk Level'),
    (CRICKET_LEVEL_REVENUE_DIVISION, 'Revenue Division Level'),
    (CRICKET_LEVEL_DISTRICT, 'District Level'),
    (CRICKET_LEVEL_ZONE, 'Zone Level'),
    (CRICKET_LEVEL_STATE, 'Tamil Nadu State Level'),
]
CRICKET_LEVEL_ORDER = {key: i for i, (key, _) in enumerate(CRICKET_LEVEL_CHOICES)}

QUALIFY_CHAMPION = 'champion'
QUALIFY_POINTS = 'points_table'
QUALIFICATION_MODE_CHOICES = [
    (QUALIFY_CHAMPION, 'Champion / final result'),
    (QUALIFY_POINTS, 'Points table'),
]


def default_cricket_tie_breakers():
    return ['points', 'wins', 'nrr', 'head_to_head']


class TournamentSeries(models.Model):
    """A named grouping of Tournament fixtures under one stage of an Event
    — e.g. "IPL" containing fixtures Demo1, Demo2, Demo3. Admin creates
    this first (just a name + description), then creates the actual dated
    fixtures inside it."""

    STAGE_INITIAL = STAGE_INITIAL
    STAGE_SEMI    = STAGE_SEMI
    STAGE_FINAL   = STAGE_FINAL
    STAGE_CHOICES = STAGE_CHOICES

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='tournament_series')
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default=STAGE_INITIAL)
    name  = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    # Match format the admin assigns once for the whole tournament: overs per
    # innings and tournament level. Every match in it uses these when live
    # scoring starts (scorers no longer type them in). Both optional — left
    # empty, the scorer picks them per match as before.
    overs = models.PositiveSmallIntegerField(null=True, blank=True)
    tournament_level = models.CharField(max_length=40, blank=True, default='')

    # Optional Tamil Nadu hierarchy metadata. Keeping these nullable preserves
    # every existing tournament/seed row and all old APIs. New hierarchical
    # tournaments select exactly one location appropriate to hierarchy_level.
    hierarchy_level = models.CharField(max_length=30, choices=CRICKET_LEVEL_CHOICES, blank=True, default='')
    zone = models.ForeignKey('geo.CricketZone', on_delete=models.PROTECT, null=True, blank=True, related_name='tournament_series')
    district = models.ForeignKey('geo.District', on_delete=models.PROTECT, null=True, blank=True, related_name='cricket_tournament_series')
    revenue_division = models.ForeignKey('geo.RevenueDivision', on_delete=models.PROTECT, null=True, blank=True, related_name='tournament_series')
    taluk = models.ForeignKey('geo.Taluk', on_delete=models.PROTECT, null=True, blank=True, related_name='tournament_series')
    village = models.ForeignKey('geo.Village', on_delete=models.PROTECT, null=True, blank=True, related_name='tournament_series')
    qualification_count = models.PositiveSmallIntegerField(default=1)
    qualification_mode = models.CharField(max_length=20, choices=QUALIFICATION_MODE_CHOICES, default=QUALIFY_CHAMPION)
    next_series = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='previous_level_series')

    # Per-tournament league points. Defaults follow standard cricket league
    # scoring while preserving old tournaments through migration defaults.
    points_for_win = models.PositiveSmallIntegerField(default=2)
    points_for_tie = models.PositiveSmallIntegerField(default=1)
    points_for_no_result = models.PositiveSmallIntegerField(default=1)
    points_for_loss = models.PositiveSmallIntegerField(default=0)
    tie_breaker_order = models.JSONField(default=default_cricket_tie_breakers, blank=True)

    # ── Cricket points-ladder settings (see events/ladder.py) ────────────
    # Cricket tournaments are ONE admin-created tournament per game. Teams
    # climb Village -> Taluk -> Revenue Division -> District -> Zone -> State
    # by earning points in challenge matches; the points needed to leave each
    # level live in CricketLevelRule. Everything below is configurable.
    ladder_enabled = models.BooleanField(default=False)
    # Top-N of every pool are the "top four": challenging one of them from
    # outside the top-N costs a ticket, and beating one is worth double points.
    top_rank_cutoff = models.PositiveSmallIntegerField(default=4)
    # Tickets a team may spend on challenging the top-N. NULL = unlimited
    # (testing). Set a number before production.
    ticket_limit = models.PositiveIntegerField(null=True, blank=True)
    # Points multiplier when a team from outside the top-N beats a top-N team.
    upset_multiplier = models.PositiveSmallIntegerField(default=2)
    # The same two teams may meet only once in this many days.
    rematch_cooldown_days = models.PositiveSmallIntegerField(default=30)
    # A challenge nobody answers is closed after this many hours (0 = never).
    challenge_expiry_hours = models.PositiveIntegerField(default=72)

    # Hierarchical progression is explicit: completing matches does not itself
    # promote teams. An authorized admin finalizes the stage after reviewing
    # results/standings, at which point qualification becomes immutable audit
    # history for that stage.
    finalized_at = models.DateTimeField(null=True, blank=True)
    finalized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='finalized_cricket_tournaments',
    )

    # Prize / gift for this tournament. The admin switches it on per tournament;
    # both apps show "Prize available" (with the details) or "No prize".
    prize_available = models.BooleanField(default=False)
    prize_title = models.CharField(max_length=200, blank=True, default='')
    prize_details = models.TextField(blank=True, default='')

    # Cover image shown on the tournament card / header in both apps.
    banner = models.ImageField(upload_to='tournament_series_banners/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'tournament series'

    def __str__(self):
        return f"{self.name} — {self.event.name} ({self.get_stage_display()})"

    @property
    def hierarchy_location_name(self):
        if self.hierarchy_level == CRICKET_LEVEL_VILLAGE and self.village_id:
            return self.village.name
        if self.hierarchy_level == CRICKET_LEVEL_TALUK and self.taluk_id:
            return self.taluk.name
        if self.hierarchy_level == CRICKET_LEVEL_REVENUE_DIVISION and self.revenue_division_id:
            return self.revenue_division.name
        if self.hierarchy_level == CRICKET_LEVEL_DISTRICT and self.district_id:
            return self.district.name
        if self.hierarchy_level == CRICKET_LEVEL_ZONE and self.zone_id:
            return self.zone.name
        if self.hierarchy_level == CRICKET_LEVEL_STATE:
            return 'Tamil Nadu'
        return ''

    def add_matches(self, count):
        """Create `count` empty 1-vs-1 match slots ("Match 1", "Match 2", ...)
        inside this tournament, continuing the numbering from whatever is
        already there. Each slot is a `Tournament` fixture with no teams
        yet — users then either join it directly or challenge a team for
        it (see TournamentRegisterTeamView / ChallengeRequest.tournament).
        Date/time/venue/registration window get the same placeholders the
        single "Create New" Initial Match flow always used."""
        start = self.fixtures.count()
        today = timezone.localdate()
        created = []
        for i in range(count):
            created.append(Tournament.objects.create(
                event=self.event, series=self, stage=self.stage,
                name=f'Match {start + i + 1}',
                date=today, time=datetime.time(9, 0), venue='TBD',
                registration_open_date=today, registration_close_date=today,
                max_teams=2,
            ))
        return created


class Tournament(models.Model):
    """A tournament fixture created under a parent Event, inside a
    TournamentSeries."""

    STAGE_INITIAL = STAGE_INITIAL
    STAGE_SEMI    = STAGE_SEMI
    STAGE_FINAL   = STAGE_FINAL
    STAGE_CHOICES = STAGE_CHOICES

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='tournaments')
    # Which named series (e.g. "IPL") this fixture belongs to. Nullable so
    # fixtures created before this field existed stay valid — they just
    # show up ungrouped.
    series = models.ForeignKey(TournamentSeries, on_delete=models.CASCADE, null=True, blank=True, related_name='fixtures')
    # Which round this tournament fixture belongs to — the Create Tournament
    # flow asks for this first (Initial Match / Semi Final / Final), same as
    # the sport is picked before an Event. Defaults to Initial Match so
    # existing rows created before this field existed stay valid.
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default=STAGE_INITIAL)
    name  = models.CharField(max_length=200)
    date  = models.DateField()
    time  = models.TimeField()
    venue = models.CharField(max_length=255)
    registration_open_date  = models.DateField()
    registration_close_date = models.DateField()
    max_teams = models.PositiveIntegerField(default=8)
    banner = models.ImageField(upload_to='tournament_banners/', null=True, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Initial Match tournaments only: the two teams that register directly
    # for this specific tournament from the User app (see
    # TournamentRegisterTeamView). Not used by Semi Final/Final fixtures,
    # which still go through the Team Challenge flow. Nullable — empty
    # until a team registers, filled left-to-right (team_a first, then
    # team_b). Once both are set, a Match is auto-created for this
    # tournament and Cricket Live Score can begin.
    team_a = models.ForeignKey(
        'Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='initial_tournaments_as_team_a'
    )
    team_b = models.ForeignKey(
        'Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='initial_tournaments_as_team_b'
    )

    class Meta:
        ordering = ['-date', '-created_at']

    def __str__(self):
        return f"{self.name} — {self.event.name} ({self.get_stage_display()})"

    @property
    def registered_teams_count(self):
        return sum(1 for t in (self.team_a_id, self.team_b_id) if t)

    @property
    def is_full(self):
        """True once both team slots for this Initial Match tournament are
        filled — registration is then closed and the match is ready."""
        return bool(self.team_a_id and self.team_b_id)

class TournamentTeamRegistration(models.Model):
    """Village-level team registration approval record.

    The existing Team and TeamMember rows remain the source of truth for the
    squad.  This model only records that a specific existing team submitted
    itself to a specific Village-level TournamentSeries and whether an
    authorized admin approved that participation.
    """

    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending Approval'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    series = models.ForeignKey(
        TournamentSeries, on_delete=models.CASCADE, related_name='team_registrations'
    )
    team = models.ForeignKey(
        Team, on_delete=models.CASCADE, related_name='tournament_registrations'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tournament_registrations_reviewed',
    )
    rejection_reason = models.TextField(blank=True, default='')
    history = models.JSONField(default=list, blank=True)

    class Meta:
        unique_together = ('series', 'team')
        ordering = ['-submitted_at']

    def __str__(self):
        return f"{self.team.name} → {self.series.name} ({self.get_status_display()})"


class TournamentQualification(models.Model):
    """Idempotent audit trail for movement between hierarchy levels.

    This does not copy a Team. It only records that an existing Team earned
    eligibility for `target_series` from actual results in `source_series`.
    """
    source_series = models.ForeignKey(TournamentSeries, on_delete=models.CASCADE, related_name='qualifications_out')
    target_series = models.ForeignKey(TournamentSeries, on_delete=models.CASCADE, related_name='qualifications_in')
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='tournament_qualifications')
    source_rank = models.PositiveSmallIntegerField(default=1)
    source_match = models.ForeignKey(Match, on_delete=models.SET_NULL, null=True, blank=True, related_name='qualification_records')
    qualified_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('source_series', 'target_series', 'team')
        ordering = ['source_rank', 'qualified_at']

    def __str__(self):
        return f"{self.team.name}: {self.source_series.name} → {self.target_series.name}"



# ══════════════════════════════════════════════════════════════════════════
# Cricket points ladder
# ══════════════════════════════════════════════════════════════════════════
# Village -> Taluk -> Revenue Division -> District -> Zone (North / South /
# East / West) -> Tamil Nadu State. One admin-created TournamentSeries holds
# the whole ladder; there is no per-location tournament, no fixture slot and
# no Initial Match / Semi Final / Final stage in this flow.

class CricketLevelRule(models.Model):
    """Points a team must have (running total, carried over between levels)
    to leave `level` and move up. For the State level it is the points at
    which a team is marked a State finalist."""
    series = models.ForeignKey(TournamentSeries, on_delete=models.CASCADE, related_name='level_rules')
    level = models.CharField(max_length=30, choices=CRICKET_LEVEL_CHOICES)
    target_points = models.PositiveIntegerField()

    class Meta:
        unique_together = ('series', 'level')
        ordering = ['id']

    def __str__(self):
        return f'{self.series.name}: {self.level} -> {self.target_points} pts'


class LadderEntry(models.Model):
    """A team's place in a cricket ladder: its current level, running points
    and record. Its location (village -> taluk -> division -> district ->
    zone) comes from the team leader's profile at the moment it joins."""
    series = models.ForeignKey(TournamentSeries, on_delete=models.CASCADE, related_name='ladder_entries')
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='ladder_entries')
    village = models.ForeignKey('geo.Village', on_delete=models.PROTECT, related_name='ladder_entries')
    level = models.CharField(max_length=30, choices=CRICKET_LEVEL_CHOICES, default=CRICKET_LEVEL_VILLAGE)

    points = models.PositiveIntegerField(default=0)
    played = models.PositiveIntegerField(default=0)
    won = models.PositiveIntegerField(default=0)
    lost = models.PositiveIntegerField(default=0)
    tied = models.PositiveIntegerField(default=0)
    no_result = models.PositiveIntegerField(default=0)
    # Net-run-rate inputs (balls, not overs, so nothing is lost to rounding).
    runs_for = models.PositiveIntegerField(default=0)
    balls_for = models.PositiveIntegerField(default=0)
    runs_against = models.PositiveIntegerField(default=0)
    balls_against = models.PositiveIntegerField(default=0)

    tickets_used = models.PositiveIntegerField(default=0)
    level_since = models.DateTimeField(default=timezone.now)
    qualified_at = models.DateTimeField(null=True, blank=True)
    history = models.JSONField(default=list, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('series', 'team')
        ordering = ['-points', '-won', 'id']
        verbose_name_plural = 'ladder entries'

    def __str__(self):
        return f'{self.team.name} @ {self.level} ({self.points} pts)'

    @property
    def nrr(self):
        if not self.balls_for and not self.balls_against:
            return 0.0
        rate_for = self.runs_for / (self.balls_for / 6) if self.balls_for else 0.0
        rate_against = self.runs_against / (self.balls_against / 6) if self.balls_against else 0.0
        return round(rate_for - rate_against, 3)
