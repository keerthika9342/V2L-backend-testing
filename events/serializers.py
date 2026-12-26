from django.db import transaction
import re

from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from .models import (
    TeamSponsor,
    Event, Team, TeamMember, ChallengeRequest, Tournament, TournamentSeries, Match, TEAM_SIZE_MAP,
    REQUIRED_PLAYERS, REQUIRED_SUBSTITUTES, REQUIRED_UMPIRES, REQUIRED_MENTORS,
    MAX_MATCHES_PER_TOURNAMENT, STAGE_INITIAL, CRICKET_LEVEL_CHOICES, LadderEntry,
)
from . import ladder


# ── Event ────────────────────────────────────────────────────────────────

class EventSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    banner_url = serializers.SerializerMethodField()
    max_members = serializers.SerializerMethodField()
    teams_count = serializers.SerializerMethodField()

    class Meta:
        model  = Event
        fields = [
            'id', 'name', 'event_type', 'event_date', 'event_time', 'venue',
            'description', 'registration_start_date', 'registration_end_date',
            'max_teams', 'max_participants', 'banner', 'banner_url', 'status',
            'created_by', 'created_by_name', 'created_at', 'updated_at',
            'max_members', 'teams_count',
        ]
        read_only_fields = ['created_by', 'status', 'created_at', 'updated_at']

    def get_banner_url(self, obj):
        request = self.context.get('request')
        if obj.banner and request:
            return request.build_absolute_uri(obj.banner.url)
        return None

    def get_max_members(self, obj):
        return obj.max_members

    def get_teams_count(self, obj):
        annotated = getattr(obj, '_teams_count', None)
        return annotated if annotated is not None else obj.teams.filter(registration_status='registered').count()

    def validate(self, attrs):
        start = attrs.get('registration_start_date', getattr(self.instance, 'registration_start_date', None))
        end   = attrs.get('registration_end_date', getattr(self.instance, 'registration_end_date', None))
        event_date = attrs.get('event_date', getattr(self.instance, 'event_date', None))
        if start and end and start > end:
            raise serializers.ValidationError({'registration_end_date': 'Registration end date must be on or after the start date.'})
        if end and event_date and end > event_date:
            raise serializers.ValidationError({'registration_end_date': 'Registration must close on or before the event date.'})
        return attrs


# ── Team member ─────────────────────────────────────────────────────────

class TeamMemberSerializer(serializers.ModelSerializer):
    team_name  = serializers.CharField(source='team.name', read_only=True)
    user_name  = serializers.CharField(source='user.full_name', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    profile_photo_url = serializers.SerializerMethodField()
    user_profile_photo_url = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    # Extra context so "My Invites" listings can show/link the event and
    # leader without a second round-trip per row.
    event = serializers.IntegerField(source='team.event_id', read_only=True)
    event_name = serializers.CharField(source='team.event.name', read_only=True)
    team_leader_name = serializers.CharField(source='team.team_leader.full_name', read_only=True)

    member_type_display = serializers.CharField(source='get_member_type_display', read_only=True)

    class Meta:
        model  = TeamMember
        fields = [
            'id', 'team', 'team_name', 'user', 'user_name', 'user_email', 'profile_photo_url', 'user_profile_photo_url',
            'member_type', 'member_type_display', 'position', 'player_number', 'status', 'status_display',
            'responded_at', 'joined_at', 'event', 'event_name', 'team_leader_name',
        ]
        read_only_fields = ['team', 'user', 'status', 'responded_at']

    def get_profile_photo_url(self, obj):
        # Keep the existing team-member photo field unchanged for the team
        # registration UI. Cricket Live Score uses user_profile_photo_url
        # below so the registered user's profile remains its single source of
        # truth without changing the existing registration workflow.
        request = self.context.get('request')
        photo = getattr(obj, 'player_photo', None)
        if not photo:
            return None
        try:
            url = photo.url
        except (ValueError, AttributeError):
            return None
        return request.build_absolute_uri(url) if request else url

    def get_user_profile_photo_url(self, obj):
        """Registered account photo used by Cricket Live Score.

        Never falls back to a team-member upload or any random/placeholder
        URL. The frontend renders its deterministic default avatar when this
        returns None.
        """
        request = self.context.get('request')
        photo = getattr(obj.user, 'profile_photo', None)
        if not photo:
            return None
        try:
            url = photo.url
        except (ValueError, AttributeError):
            return None
        return request.build_absolute_uri(url) if request else url


# ── Team ─────────────────────────────────────────────────────────────────


# ── Optional Team Manager + optional Sponsors ──────────────────────────
def _clean_mobile(value, label='Mobile number'):
    digits = re.sub(r'\D', '', value or '')
    if digits.startswith('91') and len(digits) == 12:
        digits = digits[2:]
    if not re.fullmatch(r'[6-9]\d{9}', digits):
        raise serializers.ValidationError(f'{label}: enter a valid 10-digit Indian mobile number.')
    return digits


class TeamSponsorSerializer(serializers.ModelSerializer):
    class Meta:
        model = TeamSponsor
        fields = ['id', 'name', 'contact_person', 'contact_number', 'email', 'notes']
        read_only_fields = ['id']


class SponsorListField(serializers.Field):
    """Optional list of sponsors. Accepts a real list (JSON body) or a JSON string (multipart form).
    Missing / empty / blank rows are silently ignored - sponsorship is not compulsory, so having no
    sponsor never produces a validation error. A row only needs a name if it has other details."""

    def to_internal_value(self, data):
        import json
        if isinstance(data, (bytes, str)):
            raw = data.decode() if isinstance(data, bytes) else data
            if not raw.strip():
                return []
            try:
                data = json.loads(raw)
            except ValueError:
                raise serializers.ValidationError('Sponsors must be a list.')
        if data in (None, ''):
            return []
        if not isinstance(data, list):
            raise serializers.ValidationError('Sponsors must be a list.')
        rows = []
        for i, row in enumerate(data, start=1):
            if not isinstance(row, dict):
                continue
            item = {k: str(row.get(k) or '').strip() for k in ('name', 'contact_person', 'contact_number', 'email', 'notes')}
            if not any(item.values()):
                continue  # blank row -> ignored, not an error
            if not item['name']:
                raise serializers.ValidationError(f'Sponsor {i}: add the sponsor name, or remove the row.')
            if item['contact_number']:
                item['contact_number'] = _clean_mobile(item['contact_number'], f'Sponsor {i} contact number')
            if item['email']:
                from django.core.validators import validate_email
                from django.core.exceptions import ValidationError as DjValidationError
                try:
                    validate_email(item['email'])
                except DjValidationError:
                    raise serializers.ValidationError(f'Sponsor {i}: enter a valid email address.')
            rows.append(item)
        return rows

    def to_representation(self, value):
        return value


class OptionalManagerSponsorMixin:
    """Shared by create + update: validates the optional manager and writes sponsors."""

    def validate_manager_mobile(self, value):
        value = (value or '').strip()
        return _clean_mobile(value, 'Manager mobile') if value else ''

    def validate_manager_name(self, value):
        return (value or '').strip()

    def _normalize_manager(self, attrs):
        # A manager's phone/email without a name is meaningless: treat as "no separate manager"
        # so the Team Leader stays the manager (no error shown).
        if not (attrs.get('manager_name') or '').strip():
            if 'manager_name' in attrs or 'manager_mobile' in attrs or 'manager_email' in attrs:
                attrs['manager_name'] = ''
                attrs['manager_mobile'] = ''
                attrs['manager_email'] = ''
        return attrs

    @staticmethod
    def _save_sponsors(team, rows):
        TeamSponsor.objects.filter(team=team).delete()
        TeamSponsor.objects.bulk_create([TeamSponsor(team=team, **r) for r in rows])

    def create(self, validated_data):
        rows = validated_data.pop('sponsors', [])
        with transaction.atomic():
            team = super().create(validated_data)
            if rows:
                self._save_sponsors(team, rows)
        return team

    def update(self, instance, validated_data):
        rows = validated_data.pop('sponsors', None)
        with transaction.atomic():
            team = super().update(instance, validated_data)
            if rows is not None:  # only touch sponsors when the client sent the field
                self._save_sponsors(team, rows)
        return team


class TeamSerializer(serializers.ModelSerializer):
    event_name       = serializers.CharField(source='event.name', read_only=True)
    team_leader_name = serializers.CharField(source='team_leader.full_name', read_only=True)
    logo_url         = serializers.SerializerMethodField()
    current_members  = serializers.SerializerMethodField()
    pending_members  = serializers.SerializerMethodField()
    max_members      = serializers.SerializerMethodField()
    current_players     = serializers.SerializerMethodField()
    current_substitutes  = serializers.SerializerMethodField()
    required_players     = serializers.SerializerMethodField()
    required_substitutes = serializers.SerializerMethodField()
    current_umpires  = serializers.SerializerMethodField()
    current_mentors  = serializers.SerializerMethodField()
    required_umpires = serializers.SerializerMethodField()
    required_mentors = serializers.SerializerMethodField()
    matches_played   = serializers.SerializerMethodField()
    status           = serializers.SerializerMethodField()
    status_label     = serializers.SerializerMethodField()
    # Team Challenge workflow status — one of: forming, available,
    # challenge_sent, challenge_received, accepted, matched, match_completed.
    # Independent of `status`/`status_label` above (squad-forming progress)
    # so existing consumers of those fields are unaffected.
    challenge_status       = serializers.SerializerMethodField()
    challenge_status_label = serializers.SerializerMethodField()
    # Whether this team may currently send/receive a challenge. Mirrors
    # Team.can_challenge — real 15/15 in production, relaxed to >=1 player
    # when settings.DEVELOPMENT_MODE is on (see events/models.py).
    can_challenge = serializers.BooleanField(read_only=True)
    position_breakdown = serializers.SerializerMethodField()
    rank             = serializers.SerializerMethodField()
    members          = TeamMemberSerializer(many=True, read_only=True)
    # Cricket ladder position (level / points). Full rank + pool lives in
    # GET /tournament-series/<id>/ladder/entry/.
    ladder           = serializers.SerializerMethodField()
    # Team Manager: the separate manager if one was added, otherwise the Team Leader (is_team_leader=True).
    manager          = serializers.SerializerMethodField()
    has_separate_manager = serializers.BooleanField(read_only=True)
    sponsors         = TeamSponsorSerializer(many=True, read_only=True)
    # Registration lifecycle: 'incomplete' (Continue Registration) until 11 Players + 4 Substitutes are added
    # AND the leader submits; then 'registered'.
    is_registered        = serializers.BooleanField(read_only=True)
    registration_label   = serializers.SerializerMethodField()
    registration_progress = serializers.SerializerMethodField()

    class Meta:
        model  = Team
        fields = [
            'id', 'event', 'event_name', 'name', 'logo', 'logo_url', 'description', 'ladder',
            'team_leader', 'team_leader_name', 'contact_number', 'email',
            'manager', 'has_separate_manager', 'manager_name', 'manager_mobile', 'manager_email', 'sponsors',
            'registration_status', 'is_registered', 'registration_label', 'registration_progress', 'registered_at',
            'status', 'status_label', 'challenge_status', 'challenge_status_label', 'can_challenge',
            'current_members', 'pending_members', 'max_members', 'members',
            'current_players', 'current_substitutes', 'required_players', 'required_substitutes',
            'current_umpires', 'current_mentors', 'required_umpires', 'required_mentors',
            'wins', 'losses', 'matches_played', 'position_breakdown', 'rank',
        ]
        read_only_fields = ['team_leader', 'wins', 'losses', 'registration_status', 'registered_at']

    def get_manager(self, obj):
        return obj.manager_info

    def get_logo_url(self, obj):
        request = self.context.get('request')
        if obj.logo and request:
            return request.build_absolute_uri(obj.logo.url)
        return None

    def get_current_members(self, obj):
        return obj.current_members

    def get_pending_members(self, obj):
        return obj.pending_members

    def get_max_members(self, obj):
        return obj.max_members

    def get_current_players(self, obj):
        return obj.current_players

    def get_current_substitutes(self, obj):
        return obj.current_substitutes

    def get_required_players(self, obj):
        return REQUIRED_PLAYERS

    def get_required_substitutes(self, obj):
        return REQUIRED_SUBSTITUTES

    def get_current_umpires(self, obj):
        return obj.current_umpires

    def get_current_mentors(self, obj):
        return obj.current_mentors

    def get_required_umpires(self, obj):
        return REQUIRED_UMPIRES

    def get_required_mentors(self, obj):
        return REQUIRED_MENTORS

    def get_matches_played(self, obj):
        return obj.matches_played

    def get_registration_progress(self, obj):
        return {
            'players_added': obj.squad_players_added, 'players_required': REQUIRED_PLAYERS,
            'substitutes_added': obj.squad_substitutes_added, 'substitutes_required': REQUIRED_SUBSTITUTES,
            'members_added': obj.squad_members_added, 'members_required': REQUIRED_PLAYERS + REQUIRED_SUBSTITUTES,
            'squad_complete': obj.squad_complete,
            'can_submit': (not obj.is_registered) and obj.squad_complete,
        }

    def get_registration_label(self, obj):
        if obj.is_registered:
            return 'Registered'
        return f'Incomplete - {obj.squad_members_added} of {REQUIRED_PLAYERS + REQUIRED_SUBSTITUTES} members added'

    def get_status(self, obj):
        if not obj.is_registered:
            return 'incomplete'
        return 'active' if obj.is_full else 'pending'

    def get_status_label(self, obj):
        if not obj.is_registered:
            return 'Incomplete registration - continue registration to finish'
        if obj.is_full:
            return 'Squad Full'
        label = (
            f'Forming ({obj.current_players}/{REQUIRED_PLAYERS} Players + '
            f'{obj.current_substitutes}/{REQUIRED_SUBSTITUTES} Substitutes + '
            f'{obj.current_umpires}/{REQUIRED_UMPIRES} Umpire + '
            f'{obj.current_mentors}/{REQUIRED_MENTORS} Mentor)'
        )
        if obj.pending_members:
            label += f' · {obj.pending_members} invite(s) pending'
        return label

    def _relevant_challenge(self, obj):
        """The challenge that currently determines this team's Team Challenge
        status: the live one if there is one, else the most recent approved
        (matched) one, else None (Available). In the single-umpire flow, a
        challenge is still "live" even after the opponent rejects the
        nominated umpire — it isn't terminal, the challenger just needs to
        pick another umpire and resend (see ChallengeResendView) — so
        liveness is purely status == PENDING, regardless of opponent_status."""
        live_q = Q(status=ChallengeRequest.STATUS_PENDING)
        qs = ChallengeRequest.objects.filter(Q(challenger_team=obj) | Q(opponent_team=obj))
        # `?series=<id>` on the request asks for the status inside ONE
        # tournament — a team matched in another tournament is still free here.
        request = self.context.get('request')
        sid = request.query_params.get('series') if request is not None and hasattr(request, 'query_params') else None
        if sid and str(sid).isdigit():
            qs = qs.filter(tournament__series_id=int(sid))
        live = qs.filter(live_q).order_by('-request_time').first()
        if live:
            return live
        return qs.filter(status=ChallengeRequest.STATUS_APPROVED).order_by('-request_time').first()

    def get_ladder(self, obj):
        entries = list(obj.ladder_entries.all())
        if not entries:
            return None
        e = entries[0]
        return {'series': e.series_id, 'entry': e.id, 'level': e.level,
                'level_display': ladder.level_label(e.level), 'points': e.points,
                'played': e.played, 'won': e.won, 'lost': e.lost}

    def _ladder_challenge_status(self, obj, entry):
        if ladder.has_unplayed_match(entry.series, obj.id):
            return 'matched'
        if ChallengeRequest.objects.filter(ladder_series_id=entry.series_id, challenger_team=obj,
                                           status=ChallengeRequest.STATUS_PENDING).exists():
            return 'challenge_sent'
        return 'available'

    def get_challenge_status(self, obj):
        if not obj.can_challenge:
            return 'forming'
        entries = list(obj.ladder_entries.all())
        if entries:
            return self._ladder_challenge_status(obj, entries[0])
        ch = self._relevant_challenge(obj)
        if not ch:
            return 'available'
        if ch.status == ChallengeRequest.STATUS_APPROVED:
            match = getattr(ch, 'match', None)
            if match and match.status == Match.STATUS_COMPLETED:
                return 'match_completed'
            return 'matched'
        if ch.opponent_status == ChallengeRequest.OPPONENT_DECLINED:
            # Rejected but not terminal — the challenger needs to nominate
            # a new umpire and resend to the same opponent.
            return 'umpire_rejected' if ch.challenger_team_id == obj.id else 'challenge_received'
        if ch.opponent_status == ChallengeRequest.OPPONENT_ACCEPTED:
            return 'accepted'
        return 'challenge_sent' if ch.challenger_team_id == obj.id else 'challenge_received'

    def get_challenge_status_label(self, obj):
        return {
            'forming': 'Forming Squad',
            'available': 'Available',
            'challenge_sent': 'Challenge Sent',
            'challenge_received': 'Challenge Received',
            'umpire_rejected': 'Umpire Rejected — Resend',
            'accepted': 'Awaiting Admin Approval',
            'matched': 'Matched',
            'match_completed': 'Match Completed',
        }.get(self.get_challenge_status(obj), 'Available')

    def get_position_breakdown(self, obj):
        """e.g. {'Batsman': 4, 'Bowler': 3, 'Wicket-keeper': 1, 'Unassigned': 2}"""
        breakdown: dict = {}
        for m in obj.members.filter(status=TeamMember.STATUS_ACCEPTED):
            key = m.position or 'Unassigned'
            breakdown[key] = breakdown.get(key, 0) + 1
        return breakdown

    def get_rank(self, obj):
        rank_map = self.context.get('rank_map')
        if rank_map is None:
            return None
        return rank_map.get(obj.id)


class TeamCreateSerializer(OptionalManagerSponsorMixin, serializers.ModelSerializer):
    sponsors = SponsorListField(required=False)

    class Meta:
        model  = Team
        fields = ['id', 'event', 'name', 'logo', 'description', 'contact_number', 'email',
                  'manager_name', 'manager_mobile', 'manager_email', 'sponsors']
        extra_kwargs = {k: {'required': False, 'allow_blank': True} for k in ('manager_name', 'manager_mobile', 'manager_email')}
        # DRF auto-generates a UniqueTogetherValidator for the model's
        # (event, name) constraint, which produces the raw, unfriendly
        # "The fields event, name must make a unique set." error. Turned
        # off here so our own check in validate() below can give a message
        # that actually tells the leader what to do about it.
        validators = []

    def validate_contact_number(self, value):
        # Require a valid 10-digit Indian mobile number. Accepts an
        # optional "+91"/"91" prefix, spaces, or dashes; strips them and
        # stores just the 10-digit number.
        digits = re.sub(r'\D', '', value or '')
        if digits.startswith('91') and len(digits) == 12:
            digits = digits[2:]
        if not re.fullmatch(r'[6-9]\d{9}', digits):
            raise serializers.ValidationError(
                'Enter a valid 10-digit Indian mobile number (e.g. 9876543210).'
            )
        return digits

    def validate(self, attrs):
        request = self.context['request']
        event = attrs.get('event')
        name = (attrs.get('name') or '').strip()
        user = request.user

        if event.status != Event.STATUS_OPEN:
            raise serializers.ValidationError({'event': 'Registration is not open for this event.'})

        # One user may lead/join only ONE team across the WHOLE sport (every
        # Event of this same event_type — e.g. every "Cricket" event), not
        # just this one Event row. An org can have several Cricket events
        # running side by side; a user still only ever gets one team.
        sport_teams = Team.objects.filter(event__event_type=event.event_type)
        if sport_teams.filter(team_leader=user).exists():
            raise serializers.ValidationError(
                f'You already lead a team in {event.event_type}. A user can create/lead only one {event.event_type} team.'
            )

        if TeamMember.objects.filter(team__event__event_type=event.event_type, user=user).exists():
            raise serializers.ValidationError(
                f'You are already a member of another {event.event_type} team. A user can only be on one {event.event_type} team.'
            )

        # Do not use Event.max_teams to block creation of a team profile.
        # In the current Games flow an Event is the sport container/team pool,
        # while actual Cricket participation capacity is enforced by the
        # selected Initial Match Tournament slot (team_a/team_b, max 2) in
        # TournamentRegisterTeamView / challenge approval. Seed/demo teams may
        # already fill the legacy Event.max_teams value; treating that value as
        # a team-creation cap prevents a newly registered beneficiary from even
        # creating their team before choosing a tournament. Keep the existing
        # tournament/match capacity checks authoritative instead.

        if name and Team.objects.filter(event=event, name__iexact=name).exists():
            raise serializers.ValidationError(
                {'name': f'A team named "{name}" already exists for this event. Choose a different name.'}
            )

        return self._normalize_manager(attrs)


class TeamUpdateSerializer(OptionalManagerSponsorMixin, serializers.ModelSerializer):
    """Team Leader's "Edit Team" — the only thing writable via PATCH on
    /events/teams/<id>/. Deliberately narrow: event and team_leader can
    never change here, and squad membership goes through the dedicated
    Add/Remove/Set-Position endpoints, not this serializer."""

    sponsors = SponsorListField(required=False)

    class Meta:
        model  = Team
        fields = ['id', 'name', 'logo', 'description', 'contact_number', 'email',
                  'manager_name', 'manager_mobile', 'manager_email', 'sponsors']
        extra_kwargs = {k: {'required': False, 'allow_blank': True} for k in ('manager_name', 'manager_mobile', 'manager_email')}
        validators = []

    def validate_contact_number(self, value):
        digits = re.sub(r'\D', '', value or '')
        if digits.startswith('91') and len(digits) == 12:
            digits = digits[2:]
        if not re.fullmatch(r'[6-9]\d{9}', digits):
            raise serializers.ValidationError(
                'Enter a valid 10-digit Indian mobile number (e.g. 9876543210).'
            )
        return digits

    def validate_name(self, value):
        name = (value or '').strip()
        if not name:
            raise serializers.ValidationError('Team name is required.')
        clash = Team.objects.filter(event=self.instance.event, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f'A team named "{name}" already exists for this event. Choose a different name.')
        return name

    def validate(self, attrs):
        return self._normalize_manager(attrs)


# ── Challenge request ───────────────────────────────────────────────────

class ChallengeRequestSerializer(serializers.ModelSerializer):
    challenger_team_name = serializers.CharField(source='challenger_team.name', read_only=True)
    opponent_team_name   = serializers.CharField(source='opponent_team.name', read_only=True)
    event_name            = serializers.CharField(source='event.name', read_only=True)
    team_leader_name       = serializers.CharField(source='team_leader.full_name', read_only=True)
    opponent_leader        = serializers.IntegerField(source='opponent_team.team_leader_id', read_only=True)
    opponent_leader_name   = serializers.CharField(source='opponent_team.team_leader.full_name', read_only=True)
    challenger_umpire_name = serializers.CharField(source='challenger_umpire.full_name', read_only=True)
    challenger_mentor_name = serializers.CharField(source='challenger_mentor.full_name', read_only=True)
    tournament_name        = serializers.CharField(source='tournament.name', read_only=True, default=None)
    ladder_level_display   = serializers.SerializerMethodField()
    match_id               = serializers.SerializerMethodField()

    class Meta:
        model  = ChallengeRequest
        fields = [
            'id', 'challenger_team', 'challenger_team_name',
            'opponent_team', 'opponent_team_name', 'opponent_leader', 'opponent_leader_name',
            'event', 'event_name', 'tournament', 'tournament_name', 'series', 'team_leader', 'team_leader_name',
            'challenger_umpire', 'challenger_umpire_name',
            'challenger_mentor', 'challenger_mentor_name',
            'request_time', 'opponent_status', 'opponent_responded_at', 'rejection_reason',
            'status', 'message', 'admin_note',
            'ladder_series', 'ladder_level', 'ladder_level_display', 'challenger_rank', 'opponent_rank',
            'ticket_required', 'ticket_consumed', 'expires_at', 'closed_reason', 'venue',
            'proposed_date', 'proposed_time', 'match_id',
        ]
        # challenger_umpire/challenger_mentor are auto-derived server-side
        # from the challenger team's roster (see create() below) — the
        # client never supplies them directly, since Umpire and Score Card
        # Mentor are now fixed roster roles (1 each), not picked per-challenge.
        # `tournament` IS client-writable — the challenger optionally picks
        # which fixture (e.g. Demo1/Demo2) this challenge is for.
        read_only_fields = [
            'status', 'admin_note', 'team_leader', 'opponent_status', 'opponent_responded_at',
            'rejection_reason', 'challenger_umpire', 'challenger_mentor',
            'ladder_series', 'ladder_level', 'challenger_rank', 'opponent_rank', 'ticket_required',
            'ticket_consumed', 'expires_at', 'closed_reason',
        ]

    # A series is context, not a new ChallengeRequest model field.
    series = serializers.IntegerField(write_only=True, required=False, min_value=1)

    def get_ladder_level_display(self, obj):
        return ladder.level_label(obj.ladder_level) if obj.ladder_level else ''

    def get_match_id(self, obj):
        match = getattr(obj, 'match', None)
        return match.id if match else None

    def _resolve_initial_fixture(self, attrs, challenger_team, opponent_team):
        """Non-cricket sports: pick an open Initial Match slot of the chosen tournament."""
        event_id = challenger_team.event_id
        explicit_slot = attrs.get('tournament')
        series_id = attrs.pop('series', None)
        if explicit_slot and explicit_slot.stage != STAGE_INITIAL:
            raise serializers.ValidationError({'tournament': 'Challenges must use an Initial Match fixture.'})
        if explicit_slot and series_id and explicit_slot.series_id != series_id:
            raise serializers.ValidationError({'series': 'The selected match belongs to another tournament series.'})
        if explicit_slot:
            series_id = explicit_slot.series_id

        series_qs = TournamentSeries.objects.filter(event_id=event_id, stage=STAGE_INITIAL, ladder_enabled=False)
        if series_id:
            series_qs = series_qs.filter(pk=series_id)
            if not series_qs.exists():
                raise serializers.ValidationError({'series': 'The selected tournament series does not belong to this event.'})
        eligible_series = list(series_qs.order_by('id').values_list('id', flat=True))
        if not eligible_series:
            raise serializers.ValidationError({
                'detail': 'No Initial Match tournament is configured for these teams.'
            })
        if len(eligible_series) > 1 and not series_id:
            raise serializers.ValidationError({
                'series': 'Multiple eligible tournament series exist. Open the challenge from the intended tournament.'
            })

        slots = Tournament.objects.filter(
            event_id=event_id, series_id__in=eligible_series, stage=STAGE_INITIAL
        ).exclude(
            Q(team_a__isnull=False) & Q(team_b__isnull=False)
        ).exclude(
            matches__status__in=[Match.STATUS_SCHEDULED, Match.STATUS_LIVE, Match.STATUS_COMPLETED]
        ).exclude(
            challenge_requests__status=ChallengeRequest.STATUS_PENDING
        ).distinct().order_by('id')
        if explicit_slot:
            slots = slots.filter(pk=explicit_slot.pk)

        for slot in slots:
            waiting = {tid for tid in (slot.team_a_id, slot.team_b_id) if tid}
            if waiting and not waiting.intersection({challenger_team.pk, opponent_team.pk}):
                continue
            occupied_elsewhere = Tournament.objects.filter(
                series_id=slot.series_id
            ).filter(
                Q(team_a_id__in=[challenger_team.pk, opponent_team.pk]) |
                Q(team_b_id__in=[challenger_team.pk, opponent_team.pk])
            ).exclude(pk=slot.pk).exists()
            if not occupied_elsewhere:
                attrs['tournament'] = slot
                return
        raise serializers.ValidationError({
            'detail': 'No available Initial Match fixture for this tournament and these teams. Ask an admin to create a fixture.'
        })

    def _validate_ladder(self, attrs, user, challenger_team, opponent_team):
        """Cricket: a challenge lives inside the points ladder — no fixture,
        no stage, no admin approval.  All rules are in events/ladder.py."""
        series_id = attrs.pop('series', None)
        qs = TournamentSeries.objects.filter(event_id=challenger_team.event_id, ladder_enabled=True)
        if series_id:
            qs = qs.filter(pk=series_id)
        series_list = list(qs[:2])
        if not series_list:
            raise serializers.ValidationError({'detail': 'No cricket tournament has been created for this game yet. Ask an admin to create one.'})
        if len(series_list) > 1:
            # Tournaments run one after another: the one still running is the one meant.
            running = [s for s in qs if s.finalized_at is None]
            if len(running) != 1:
                raise serializers.ValidationError({'series': 'Several cricket tournaments exist — say which one this challenge is for.'})
            series_list = running
        series = series_list[0]
        ladder.expire_stale(series)
        check = ladder.evaluate_challenge(series, challenger_team, opponent_team)
        if not check.ok:
            raise serializers.ValidationError({'detail': check.reason, 'code': check.code})
        attrs['ladder_series'] = series
        attrs['team_leader'] = user
        attrs['event'] = challenger_team.event
        return attrs

    def validate(self, attrs):
        request = self.context['request']
        user = request.user
        challenger_team = attrs.get('challenger_team')
        opponent_team = attrs.get('opponent_team')
        event = attrs.get('event')

        if challenger_team.team_leader_id != user.id:
            raise serializers.ValidationError('Only the team leader can send a challenge on behalf of the team.')

        if opponent_team.id == challenger_team.id:
            raise serializers.ValidationError('A team cannot challenge itself.')

        if opponent_team.event_id != challenger_team.event_id:
            raise serializers.ValidationError(
                'You can only challenge teams registered for the same event as your team.'
            )

        if event and event.id != challenger_team.event_id:
            raise serializers.ValidationError('The event on this challenge must match your own team\'s event.')

        if ladder.is_cricket_event(challenger_team.event):
            return self._validate_ladder(attrs, user, challenger_team, opponent_team)

        if not challenger_team.is_registered:
            raise serializers.ValidationError(
                'Your team registration is incomplete. Continue registration (add all 15 members and submit) before you can challenge another team.'
            )
        if not challenger_team.can_challenge:
            raise serializers.ValidationError(
                'Your squad must be complete (11 Players + 4 Substitutes + 1 Umpire + 1 Score Card Mentor, all accepted) before you can challenge another team.'
            )

        if not opponent_team.is_registered:
            raise serializers.ValidationError(
                f'"{opponent_team.name}" has not completed its registration and cannot be challenged.'
            )
        if not opponent_team.can_challenge:
            raise serializers.ValidationError(
                f'"{opponent_team.name}" does not have a complete squad yet and cannot be challenged.'
            )

        self._resolve_initial_fixture(attrs, challenger_team, opponent_team)
        tournament = attrs.get('tournament')
        if tournament and tournament.event_id != challenger_team.event_id:
            raise serializers.ValidationError('That tournament fixture does not belong to this event.')

        # Initial Match slots (the "Match N" slots inside a Tournament) take
        # exactly one 1-vs-1 pairing, and each team plays in just one slot —
        # same rule the direct "Join" flow enforces.
        if tournament and tournament.stage == STAGE_INITIAL:
            if tournament.is_full or Match.objects.filter(tournament=tournament).exclude(
                status=Match.STATUS_CANCELLED
            ).exists():
                raise serializers.ValidationError('That match already has both teams.')
            if ChallengeRequest.objects.filter(tournament=tournament, status=ChallengeRequest.STATUS_PENDING).exists():
                raise serializers.ValidationError('A challenge is already in progress for that match.')
            waiting = {t for t in (tournament.team_a_id, tournament.team_b_id) if t}
            if waiting and not (waiting & {challenger_team.id, opponent_team.id}):
                raise serializers.ValidationError(
                    'A team is already waiting in that match — join it, or challenge that team.'
                )
            if Tournament.objects.filter(
                Q(team_a__in=[challenger_team, opponent_team]) | Q(team_b__in=[challenger_team, opponent_team]),
                series_id=tournament.series_id,
            ).exclude(pk=tournament.pk).exists():
                raise serializers.ValidationError('One of these teams is already registered in another match of this tournament.')

        if not challenger_team.accepted_umpire:
            raise serializers.ValidationError('Your team needs an accepted Umpire before you can send a challenge.')

        # A "live" challenge is one that hasn't resulted in a scheduled
        # match yet — i.e. still status == PENDING. A rejected umpire
        # nomination is NOT terminal in this flow (the challenger resends
        # with a new umpire to the same opponent), so it still counts as
        # live: only one such challenge may involve a given team at a time,
        # so a team can't juggle multiple challenges or be challenged again
        # once it's already spoken for.
        # Judged PER TOURNAMENT: busy/matched in "Demo" says nothing about
        # a different tournament. (No tournament picked = the old global check.)
        scope = tournament.series_id if tournament else Team._ALL
        where = ' in this tournament' if tournament else ''

        if challenger_team.has_active_challenge_in(scope):
            raise serializers.ValidationError(f'Your team already has an active challenge in progress{where}.')

        if opponent_team.has_active_challenge_in(scope):
            raise serializers.ValidationError(
                f'"{opponent_team.name}" already has an active challenge in progress{where} and cannot be challenged right now.'
            )

        # Once a challenge has been fully approved, both teams are locked
        # into that match (within its tournament).
        if challenger_team.is_matched_in(scope):
            raise serializers.ValidationError(f'Your team is already matched{where} and cannot send another challenge.')

        if opponent_team.is_matched_in(scope):
            raise serializers.ValidationError(
                f'"{opponent_team.name}" is already matched{where} and cannot be challenged.'
            )

        attrs['team_leader'] = user
        attrs['event'] = challenger_team.event
        return attrs

    def create(self, validated_data):
        series = validated_data.get('ladder_series')
        if series is not None:
            try:
                return ladder.create_challenge(
                    series, validated_data['challenger_team'], validated_data['opponent_team'],
                    self.context['request'].user, message=validated_data.get('message', ''),
                    venue=validated_data.get('venue', ''), proposed_date=validated_data.get('proposed_date'),
                    proposed_time=validated_data.get('proposed_time'))
            except ladder.LadderError as exc:
                raise serializers.ValidationError({'detail': exc.message, 'code': exc.code})
        # challenger_umpire / challenger_mentor are always derived from the
        # challenger team's current roster, never taken from client input
        # (see read_only_fields above) — Umpire and Score Card Mentor are
        # fixed 1-per-team roles now, not chosen per-challenge.
        challenger_team = validated_data['challenger_team']
        umpire_member = challenger_team.accepted_umpire
        mentor_member = challenger_team.accepted_mentor
        validated_data['challenger_umpire'] = umpire_member.user if umpire_member else None
        validated_data['challenger_mentor'] = mentor_member.user if mentor_member else None
        with transaction.atomic():
            slot = validated_data.get('tournament')
            if slot:
                Tournament.objects.select_for_update().get(pk=slot.pk)
                if (ChallengeRequest.objects.filter(tournament=slot, status=ChallengeRequest.STATUS_PENDING).exists()
                        or Match.objects.filter(tournament=slot).exclude(status=Match.STATUS_CANCELLED).exists()
                        or Tournament.objects.filter(pk=slot.pk, team_a__isnull=False, team_b__isnull=False).exists()):
                    raise serializers.ValidationError({'detail': 'This match slot is no longer available. Please retry.'})
            return super().create(validated_data)


# ── Available users (for "Add Members" dialog) ─────────────────────────

class AvailableUserSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    mobile = serializers.CharField()
    area_name = serializers.SerializerMethodField()
    profile_photo = serializers.SerializerMethodField()

    def get_profile_photo(self, obj):
        photo = getattr(obj, 'profile_photo', None)
        if not photo:
            return None
        try:
            url = photo.url
        except (ValueError, AttributeError):
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(url) if request else url

    def get_area_name(self, obj):
        return obj.area.name if getattr(obj, 'area', None) else None


# ── Tournament ───────────────────────────────────────────────────────────

class CricketLevelRuleField(serializers.Field):
    """``[{"level": "village", "target_points": 10}, ...]`` in and out."""

    def to_representation(self, series):
        if not series.ladder_enabled:
            return []
        targets = ladder.targets_for(series)
        return [{'level': lvl, 'label': ladder.level_label(lvl), 'target_points': targets[lvl]}
                for lvl in ladder.LEVELS]

    def get_attribute(self, instance):
        return instance

    def to_internal_value(self, data):
        if isinstance(data, dict):
            mapping = data
        elif isinstance(data, list):
            try:
                mapping = {row['level']: row['target_points'] for row in data}
            except (TypeError, KeyError):
                raise serializers.ValidationError('Use a list like [{"level": "village", "target_points": 10}, ...].')
        else:
            raise serializers.ValidationError('Use a list like [{"level": "village", "target_points": 10}, ...].')
        unknown = set(mapping) - set(ladder.LEVELS)
        if unknown:
            raise serializers.ValidationError(f'Unknown level(s): {", ".join(sorted(unknown))}.')
        return mapping


class TournamentSeriesSerializer(serializers.ModelSerializer):
    """A tournament the admin creates.

    * Cricket: ONE tournament per game that holds the whole points ladder —
      ``level_rules`` are the points needed to leave each level
      (Village -> Taluk -> Revenue Division -> District -> Zone -> State).
      There are no match slots or Initial / Semi / Final stages.
    * Every other sport keeps its original fixture-slot behaviour
      (``match_count`` pre-creates empty "Match N" slots).
    """
    event_name = serializers.CharField(source='event.name', read_only=True)
    stage_display = serializers.CharField(source='get_stage_display', read_only=True)
    fixture_count = serializers.IntegerField(source='fixtures.count', read_only=True)
    match_count = serializers.IntegerField(
        write_only=True, required=False, default=0, min_value=0, max_value=MAX_MATCHES_PER_TOURNAMENT,
    )
    open_slots = serializers.SerializerMethodField()
    completed_matches = serializers.SerializerMethodField()
    teams_count = serializers.SerializerMethodField()
    banner_url = serializers.SerializerMethodField()
    level_rules = CricketLevelRuleField(required=False)
    finalized_by_name = serializers.CharField(source='finalized_by.full_name', read_only=True, default=None)
    ladder_summary = serializers.SerializerMethodField()
    hierarchy_level_display = serializers.CharField(source='get_hierarchy_level_display', read_only=True)
    district_id = serializers.SerializerMethodField()
    district_name = serializers.SerializerMethodField()
    place_name = serializers.SerializerMethodField()
    next_series_name = serializers.CharField(source='next_series.name', read_only=True, default=None)
    pending_registrations = serializers.SerializerMethodField()
    qualification_only = serializers.SerializerMethodField()
    competition_status = serializers.SerializerMethodField()
    competition_status_display = serializers.SerializerMethodField()
    is_championship_final = serializers.SerializerMethodField()

    class Meta:
        model  = TournamentSeries
        read_only_fields = ['finalized_at', 'finalized_by', 'ladder_enabled', 'next_series']
        fields = [
            'id', 'event', 'event_name', 'stage', 'stage_display', 'name', 'description',
            'overs', 'tournament_level',
            'ladder_enabled', 'level_rules', 'top_rank_cutoff', 'ticket_limit', 'upset_multiplier',
            'rematch_cooldown_days', 'challenge_expiry_hours',
            'points_for_win', 'points_for_tie', 'points_for_no_result', 'points_for_loss',
            'finalized_at', 'finalized_by', 'finalized_by_name', 'ladder_summary',
            'competition_status', 'competition_status_display',
            'prize_available', 'prize_title', 'prize_details',
            'hierarchy_level', 'hierarchy_level_display', 'zone', 'district', 'revenue_division', 'taluk', 'village',
            'district_id', 'district_name', 'place_name', 'qualification_count', 'next_series', 'next_series_name', 'pending_registrations',
            'qualification_only', 'is_championship_final', 'banner', 'banner_url', 'fixture_count', 'match_count', 'open_slots', 'completed_matches',
            'teams_count', 'created_at',
        ]

    def get_banner_url(self, obj):
        request = self.context.get('request')
        if obj.banner and request:
            return request.build_absolute_uri(obj.banner.url)
        return None

    def _slot_data(self, obj):
        cached = getattr(obj, '_slot_cache', None)
        if cached is None:
            if obj.ladder_enabled:
                matches = list(Match.objects.filter(series=obj).exclude(status=Match.STATUS_CANCELLED))
                cached = {
                    'open': 0,
                    'completed': sum(1 for m in matches if m.status == Match.STATUS_COMPLETED),
                    'teams': LadderEntry.objects.filter(series=obj).count(),
                }
            else:
                fixtures = list(obj.fixtures.all())
                matches = list(Match.objects.filter(series=obj).exclude(status=Match.STATUS_CANCELLED))
                matched_ids = {m.tournament_id for m in matches if m.tournament_id}
                team_ids = set()
                for f in fixtures:
                    team_ids.update(t for t in (f.team_a_id, f.team_b_id) if t)
                for m in matches:
                    team_ids.update((m.team_a_id, m.team_b_id))
                cached = {
                    'open': sum(1 for f in fixtures if not f.is_full and f.id not in matched_ids),
                    'completed': sum(1 for m in matches if m.status == Match.STATUS_COMPLETED and m.stage == STAGE_INITIAL),
                    'teams': len(team_ids),
                }
            obj._slot_cache = cached
        return cached

    def get_open_slots(self, obj):
        return self._slot_data(obj)['open']

    def get_completed_matches(self, obj):
        return self._slot_data(obj)['completed']

    def get_teams_count(self, obj):
        return self._slot_data(obj)['teams']

    def get_district_id(self, obj):
        from .level_tournaments import district_of
        district = district_of(obj)
        return district.pk if district else None

    def get_district_name(self, obj):
        from .level_tournaments import district_of
        district = district_of(obj)
        return district.name if district else None

    def get_place_name(self, obj):
        from . import level_tournaments
        place = level_tournaments.place_of(obj) if obj.hierarchy_level else None
        return place[1] if place else ('Tamil Nadu' if obj.ladder_enabled else None)

    def get_qualification_only(self, obj):
        from . import level_tournaments
        return level_tournaments.is_qualification_only(obj)

    def get_pending_registrations(self, obj):
        return obj.team_registrations.filter(status='pending').count() if obj.hierarchy_level else 0

    def get_ladder_summary(self, obj):
        if not obj.ladder_enabled:
            return None
        return ladder.overview_payload(obj)

    def get_competition_status(self, obj):
        if not obj.ladder_enabled:
            return ''
        return 'finalized' if obj.finalized_at else 'active'

    def get_is_championship_final(self, obj):
        return obj.hierarchy_level == 'district'

    def get_competition_status_display(self, obj):
        if not obj.ladder_enabled:
            return ''
        if obj.hierarchy_level and obj.finalized_at:      # level tournament: closed, best teams moved up (or crowned)
            return 'Qualified for next stage' if obj.next_series_id else 'Completed'
        return 'Top 4 finalized' if obj.finalized_at else 'In progress'

    def validate_overs(self, value):
        if value is not None and not 1 <= value <= 100:
            raise serializers.ValidationError('Overs must be between 1 and 100.')
        return value

    MAX_BANNER_MB = 10

    def validate_banner(self, value):
        if value and getattr(value, 'size', 0) > self.MAX_BANNER_MB * 1024 * 1024:
            raise serializers.ValidationError(f'Image is too large — keep it under {self.MAX_BANNER_MB} MB.')
        return value

    def validate_tournament_level(self, value):
        from . import cricket
        if value and value not in cricket.ACCEPTED_TOURNAMENT_LEVELS:
            raise serializers.ValidationError(f'Must be one of: {", ".join(cricket.TOURNAMENT_LEVELS)}.')
        return value

    PLACE_FIELDS = ('zone', 'district', 'revenue_division', 'taluk', 'village')

    def _validate_scope(self, attrs, event):
        """Area tournaments: four levels only, each held over one AREA picked from the geography tables
        (Village Level -> a Taluk, Taluk Level -> a Taluk, Revenue Division Level -> a Revenue Division,
        District Level -> a District).  No level = the classic all-Tamil-Nadu ladder.
        Any number of tournaments may run at once, but never two open ones for the same level and area."""
        inst = self.instance
        level = attrs.get('hierarchy_level', getattr(inst, 'hierarchy_level', ''))
        if not level:
            return
        if 'qualification_count' in attrs and attrs['qualification_count'] < 1:
            raise serializers.ValidationError({'qualification_count': 'At least 1 team must qualify.'})
        area_field = ladder.AREA_FIELD.get(level)
        scope_keys = ('hierarchy_level', *self.PLACE_FIELDS)
        changed = inst is None or any(
            k in attrs and attrs[k] != getattr(inst, k) for k in scope_keys)
        if not changed:
            return
        if area_field is None:
            raise serializers.ValidationError(
                {'hierarchy_level': 'Choose Village, Taluk, Revenue Division or District level.'})
        if inst is not None and (inst.ladder_entries.exists() or inst.team_registrations.exists()):
            raise serializers.ValidationError(
                {'hierarchy_level': 'Teams already registered here — the level and area can no longer change.'})
        area = attrs.get(area_field)
        if area is None:
            raise serializers.ValidationError({area_field: f'Pick the {area_field.replace("_", " ")} this tournament is for.'})
        for f in self.PLACE_FIELDS:
            attrs[f] = area if f == area_field else None
        if area_field == 'district' and area.state.name.strip().lower() != 'tamil nadu':
            raise serializers.ValidationError({'district': 'Only Tamil Nadu districts can host a tournament.'})
        clash = TournamentSeries.objects.filter(event=event, ladder_enabled=True, hierarchy_level=level,
                                                finalized_at__isnull=True, **{area_field: area})
        if inst is not None:
            clash = clash.exclude(pk=inst.pk)
        clash = clash.first()
        if clash is not None:
            raise serializers.ValidationError(
                {'hierarchy_level': f'"{clash.name}" is already running for this level and area. '
                                    'Finish it or pick another area.'})

    def validate(self, attrs):
        event = attrs.get('event', getattr(self.instance, 'event', None))
        is_cricket = bool(event and ladder.is_cricket_event(event))
        if self.instance is not None and self.instance.ladder_enabled:
            is_cricket = True

        if attrs.get('match_count') and is_cricket:
            raise serializers.ValidationError(
                {'match_count': 'Cricket has no match slots — teams challenge each other inside the ladder.'})

        if is_cricket:
            # Cricket is always the ladder: no Initial / Semi / Final stage.
            attrs['stage'] = STAGE_INITIAL
            self._validate_scope(attrs, event)
            prize_on = attrs.get('prize_available', getattr(self.instance, 'prize_available', False))
            prize_title = attrs.get('prize_title', getattr(self.instance, 'prize_title', ''))
            if prize_on and not (prize_title or '').strip():
                raise serializers.ValidationError({'prize_title': 'Say what the prize / gift is, or switch the prize off.'})
            area_level = attrs.get('hierarchy_level', getattr(self.instance, 'hierarchy_level', ''))
            if area_level in ladder.AREA_LEVELS_ORDER:
                if self.instance is None or 'top_rank_cutoff' in attrs:
                    attrs['top_rank_cutoff'] = 4
                if (self.instance is None or 'ticket_limit' in attrs) and attrs.get('ticket_limit', getattr(self.instance, 'ticket_limit', None)) is None:
                    attrs['ticket_limit'] = ladder.AREA_TICKET_DEFAULT
                if 'level_rules' in attrs:
                    attrs['level_rules'] = dict(ladder.DEFAULT_TARGETS)
            if 'level_rules' in attrs:
                current = ladder.targets_for(self.instance) if self.instance is not None else dict(ladder.DEFAULT_TARGETS)
                try:
                    ladder.validate_targets({**current, **attrs['level_rules']})
                except ladder.LadderError as exc:
                    raise serializers.ValidationError({'level_rules': exc.message})
            cutoff = attrs.get('top_rank_cutoff', getattr(self.instance, 'top_rank_cutoff', 4))
            if cutoff < 1:
                raise serializers.ValidationError({'top_rank_cutoff': 'Must be at least 1.'})
            if attrs.get('upset_multiplier', 2) < 1:
                raise serializers.ValidationError({'upset_multiplier': 'Must be at least 1.'})
            if 'rematch_cooldown_days' in attrs and attrs['rematch_cooldown_days'] < 1:
                raise serializers.ValidationError({'rematch_cooldown_days': 'Must be at least 1 day.'})

        for field in ('points_for_win', 'points_for_tie', 'points_for_no_result', 'points_for_loss'):
            value = attrs.get(field)
            if value is not None and value > 20:
                raise serializers.ValidationError({field: 'Points must be between 0 and 20.'})

        if self.instance is not None and self.instance.finalized_at:
            locked = {'level_rules', 'top_rank_cutoff', 'points_for_win', 'points_for_tie',
                      'points_for_no_result', 'points_for_loss', 'upset_multiplier'}
            if locked.intersection(attrs.keys()):
                raise serializers.ValidationError(
                    {'detail': 'The Tamil Nadu top four is finalized. Points settings are locked — reopen the tournament first.'})
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if ladder.is_area(instance):
            data['top_rank_cutoff'] = ladder.top_cutoff(instance)
            data['ticket_limit'] = ladder.ticket_limit_for(instance)
            data['level_rules'] = [{'level': level, 'target_points': target}
                                   for level, target in ladder.targets_for(instance).items()]
        return data

    @transaction.atomic
    def create(self, validated_data):
        count = validated_data.pop('match_count', 0)
        rules = validated_data.pop('level_rules', None)
        event = validated_data['event']
        if ladder.is_cricket_event(event):
            validated_data['ladder_enabled'] = True
        series = super().create(validated_data)
        if series.ladder_enabled:
            ladder.ensure_level_rules(series, rules)
        elif count:
            series.add_matches(count)
        return series

    @transaction.atomic
    def update(self, instance, validated_data):
        validated_data.pop('match_count', None)  # only meaningful on create
        rules = validated_data.pop('level_rules', None)
        instance = super().update(instance, validated_data)
        if instance.ladder_enabled:
            ladder.ensure_level_rules(instance, rules)
        return instance


class TournamentSerializer(serializers.ModelSerializer):
    banner_url = serializers.SerializerMethodField()
    event_name = serializers.CharField(source='event.name', read_only=True)
    stage_display = serializers.CharField(source='get_stage_display', read_only=True)
    series_name = serializers.CharField(source='series.name', read_only=True, default=None)
    # Initial Match only — the two teams that have directly registered for
    # this tournament (see TournamentRegisterTeamView). Read-only: teams
    # register themselves via the dedicated endpoint, never through a
    # plain create/update of the tournament.
    team_a_name = serializers.CharField(source='team_a.name', read_only=True, default=None)
    team_b_name = serializers.CharField(source='team_b.name', read_only=True, default=None)
    registered_teams_count = serializers.IntegerField(read_only=True)
    is_full = serializers.BooleanField(read_only=True)
    # Where this match slot stands, so the apps don't each re-derive it:
    #   open               — no team yet
    #   waiting            — one team joined, waiting for an opponent
    #   challenge_pending  — a challenge for this slot is awaiting responses/approval
    #   scheduled | live | completed — its Match exists (see match_id)
    slot_status = serializers.SerializerMethodField()
    match_id = serializers.SerializerMethodField()

    class Meta:
        model  = Tournament
        fields = [
            'id', 'event', 'event_name', 'series', 'series_name', 'stage', 'stage_display', 'name', 'date', 'time', 'venue',
            'registration_open_date', 'registration_close_date', 'max_teams',
            'banner', 'banner_url', 'description', 'created_at',
            'team_a', 'team_a_name', 'team_b', 'team_b_name', 'registered_teams_count', 'is_full',
            'slot_status', 'match_id',
        ]
        read_only_fields = ['team_a', 'team_b']
        extra_kwargs = {
            # Only the Initial Match "Create New" flow (name + optional
            # description) is allowed to omit these — see validate() below,
            # which fills sane defaults for that case. Semi Final/Final
            # fixtures still get real values from the admin form as before.
            'date': {'required': False},
            'time': {'required': False},
            'venue': {'required': False},
            'registration_open_date': {'required': False},
            'registration_close_date': {'required': False},
        }


    def get_banner_url(self, obj):
        request = self.context.get('request')
        if obj.banner and request:
            return request.build_absolute_uri(obj.banner.url)
        return None

    def _live_match(self, obj):
        # `.all()` (not .filter/.first) so a prefetch_related('matches')
        # on the queryset is actually used.
        live = [m for m in obj.matches.all() if m.status != Match.STATUS_CANCELLED]
        return live[0] if live else None

    def get_match_id(self, obj):
        m = self._live_match(obj)
        return m.id if m else None

    def get_slot_status(self, obj):
        m = self._live_match(obj)
        if m:
            return m.status
        if any(c.status == ChallengeRequest.STATUS_PENDING for c in obj.challenge_requests.all()):
            return 'challenge_pending'
        if obj.registered_teams_count == 1:
            return 'waiting'
        return 'open' if obj.registered_teams_count == 0 else 'scheduled'

    def validate(self, attrs):
        stage = attrs.get('stage', getattr(self.instance, 'stage', Tournament.STAGE_INITIAL))

        # Initial Match fixtures are always a single 1-vs-1 matchup — force
        # max_teams to 2 server-side regardless of what's submitted, so this
        # can't be bypassed by a stale frontend default or a raw API call.
        if stage == Tournament.STAGE_INITIAL:
            attrs['max_teams'] = 2
            # Admin's "Create New" for Initial Match only asks for a name
            # and an optional description — everything else the model still
            # needs (date/time/venue/registration window) gets a sensible
            # placeholder here, on creation only, so existing rows aren't
            # ever silently overwritten by a later unrelated edit.
            if self.instance is None:
                import datetime as _dt
                today = timezone.localdate()
                attrs.setdefault('date', today)
                attrs.setdefault('time', _dt.time(9, 0))
                attrs.setdefault('venue', 'TBD')
                attrs.setdefault('registration_open_date', today)
                attrs.setdefault('registration_close_date', today)
            return attrs

        start = attrs.get('registration_open_date', getattr(self.instance, 'registration_open_date', None))
        end   = attrs.get('registration_close_date', getattr(self.instance, 'registration_close_date', None))
        date  = attrs.get('date', getattr(self.instance, 'date', None))
        if start and end and start > end:
            raise serializers.ValidationError({'registration_close_date': 'Registration close date must be on or after the open date.'})
        if end and date and end > date:
            raise serializers.ValidationError({'registration_close_date': 'Registration must close on or before the tournament date.'})

        return attrs


# ── Match (auto-created on challenge approval) ──────────────────────────

class MatchSerializer(serializers.ModelSerializer):
    team_a_name = serializers.CharField(source='team_a.name', read_only=True)
    team_b_name = serializers.CharField(source='team_b.name', read_only=True)
    event_name = serializers.CharField(source='event.name', read_only=True)
    stage_display = serializers.CharField(source='get_stage_display', read_only=True)
    tournament_name = serializers.CharField(source='tournament.name', read_only=True, default=None)
    # Whether the current request's user may go-live / update the score /
    # complete this match — the event's manager (creator/admin), or either
    # team's accepted Umpire / Score Card Mentor. Purely informational for
    # the frontend to decide whether to show the Live Score controls.
    can_manage = serializers.SerializerMethodField()
    # Full derived ball-by-ball scorecard (see events/cricket.py) —
    # {"active": False} until the scorer has started cricket scoring.
    cricket = serializers.SerializerMethodField()
    # Format assigned by the admin on the match's tournament (null = scorer chooses).
    config_overs = serializers.IntegerField(source='series.overs', read_only=True, default=None)
    config_level = serializers.SerializerMethodField()
    ladder_level_display = serializers.SerializerMethodField()

    class Meta:
        model  = Match
        fields = [
            'id', 'event', 'event_name', 'challenge', 'stage', 'stage_display',
            'ladder_level', 'ladder_level_display', 'ladder_upset', 'ladder_points',
            'tournament', 'tournament_name', 'series', 'config_overs', 'config_level',
            'team_a', 'team_a_name', 'team_b', 'team_b_name',
            'date', 'time', 'venue', 'status',
            'team_a_score', 'team_b_score', 'created_at', 'can_manage', 'cricket',
        ]
        read_only_fields = ['challenge', 'team_a', 'team_b', 'event', 'tournament', 'series',
                            'ladder_level', 'ladder_upset', 'ladder_points']

    def get_ladder_level_display(self, obj):
        return ladder.level_label(obj.ladder_level) if obj.ladder_level else ''

    def get_config_level(self, obj):
        """The level fixed for this match, or None when the scorer chooses it.  Mirrors MatchCricketInitView:
        a ladder match is always labelled with its ladder level, otherwise the tournament's level (if any)."""
        if obj.ladder_level:
            return ladder.level_label(obj.ladder_level)
        return obj.series.tournament_level or None if obj.series_id else None

    def get_can_manage(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return False
        from .views import _is_match_authorized
        return _is_match_authorized(user, obj)

    def get_cricket(self, obj):
        from . import cricket
        return cricket.summarize(obj)
