# Events / Team backend — what was wrong & what's in this update

> **Naming note:** the frontend now calls this feature "Games" (`pages/games/`,
> `api/games.ts`, routes under `/app/games`). The Django app, its tables, and
> its API routes are intentionally still named `events` — renaming those would
> mean an app-label/table migration and would break the `ChallengeRequest`
> foreign key in `notifications/models.py`. Nothing below needs to change for
> that: `event_type` is still free text and already accepts any sport name the
> "Choose a Game" screen sends it.

## The bug
Your `events` frontend (`api/events.ts`, `EventsPage`, `CreateTeamPage`,
`TeamDetailPage`, `AdminEventsPage`, etc.) calls `/api/events/...`, but there
was **no `events` app in the Django backend at all** — none of those routes
existed. So "Add Members" was silently failing / not persisting, which is why
added team members never showed up: there was nothing on the server to save
them.

## What's included
A complete `events` Django app implementing exactly the contract your
frontend already expects:

- `Event` — tournament/event with sport type, dates, venue, banner, status.
  `max_members` is derived server-side per sport (Cricket 13, Football 11,
  Volleyball 6, Basketball 5, Badminton 2, Tennis 2) — keep this in sync with
  `sportMeta.ts` if you ever add a sport.
- `Team` — belongs to an event, has a leader. **The leader is automatically
  added as the first squad member on creation** (this was the missing piece
  behind "team member add not show user").
- `TeamMember` — the actual join table between `Team` and `accounts.User`.
- `ChallengeRequest` — one team leader challenging another team, admin
  approves/rejects.

### Endpoints (all under `/api/events/`)
```
GET/POST   events/
GET/PATCH/DELETE  events/<id>/
POST       events/<id>/close_registration/
GET        events/<id>/available_users/
GET/POST   teams/                       (?event=<id> to filter)
GET/DELETE teams/<id>/
GET        teams/<id>/members/
POST       teams/<id>/add_members/      { "members": [user_id, ...] }
POST       teams/<id>/remove_member/    { "member": team_member_id }
GET/POST   challenge-requests/
GET        challenge-requests/<id>/
POST       challenge-requests/<id>/approve/   (admin only)
POST       challenge-requests/<id>/reject/    (admin only)
```

### Key behavior
- `available_users` excludes anyone already on a team for that event, **and**
  anyone already on a team for a *different* event on the same date (matches
  the "Users already committed to another event on the same date" note in
  `TeamDetailPage`).
- `add_members` validates slot count, rejects inactive/missing users, blocks
  double-booking on the same date, and returns the full updated `Team`
  (with `members`) so the UI has real user data immediately.
- `remove_member` refuses to remove the team leader.
- A user can only lead one team per event (enforced server-side too, not
  just the client-side check in `CreateTeamPage`).
- A challenge can only be sent once a squad is full, only by that team's
  leader, and only admins can approve/reject.
- Notifications are sent on: member added/removed, challenge requested,
  challenge approved/rejected (new types added to `notifications/models.py`
  — see below).

## Files in this zip
- `events/` — the whole new app (models, serializers, views, urls, admin,
  and one migration `0001_initial.py`, already generated and verified).
- `core/settings.py` — `'events'` added to `INSTALLED_APPS`.
- `core/urls.py` — `path('api/events/', include('events.urls'))` added.
- `notifications/models.py` — 5 new `TYPE_CHOICES` entries for event-related
  notifications (`event_team_member_added`, `event_team_member_removed`,
  `event_challenge_request`, `event_challenge_approved`,
  `event_challenge_rejected`). This is a metadata-only change (no new DB
  column), so it's safe to drop in without a migration for `notifications`.

## How to apply
1. Copy `events/` into your backend project root (next to `work_org/`,
   `accounts/`, etc.).
2. Merge the three one-line-ish changes into your existing
   `core/settings.py`, `core/urls.py`, and `notifications/models.py` (or just
   overwrite them with the versions here — they're your originals plus these
   edits, nothing else touched).
3. Run:
   ```
   python manage.py makemigrations notifications   # picks up the new choices, usually a no-op
   python manage.py migrate
   ```
   `events/migrations/0001_initial.py` is already included and has been
   tested (see below), so `migrate` will create the four new tables directly.

## Tested
I ran this against a local SQLite copy of your project (schema only, no
data) end-to-end via Django's test client: create event → create team
(leader auto-joins) → `available_users` correctly excludes committed users →
`add_members` adds two real users and they appear in `members` with correct
`user_name`/`user_email` → `members/` list endpoint → `remove_member` →
full-squad → challenge request → non-admin approve blocked (403) → admin
approve → re-approve blocked (400, already decided) → close registration.
All passed.
