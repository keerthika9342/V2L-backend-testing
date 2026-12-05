from django.contrib import admin
from .models import Event, Team, TeamMember, TeamSponsor, ChallengeRequest


class TeamMemberInline(admin.TabularInline):
    model = TeamMember
    extra = 0
    autocomplete_fields = ['user']


class TeamSponsorInline(admin.TabularInline):
    model = TeamSponsor
    extra = 0


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ['name', 'event_type', 'event_date', 'status', 'max_teams', 'created_by']
    list_filter = ['event_type', 'status']
    search_fields = ['name', 'venue']


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ['name', 'event', 'team_leader', 'current_members', 'max_members']
    list_filter = ['event']
    search_fields = ['name', 'team_leader__full_name']
    inlines = [TeamMemberInline, TeamSponsorInline]


@admin.register(ChallengeRequest)
class ChallengeRequestAdmin(admin.ModelAdmin):
    list_display = ['challenger_team', 'opponent_team', 'event', 'status', 'request_time']
    list_filter = ['status', 'event']
