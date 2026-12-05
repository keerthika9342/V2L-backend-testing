> **Cricket update:** the cricket flow (initial match / semi-final / final / hierarchy qualification) was replaced by the points ladder — see `CRICKET_LADDER_FLOW.md`. The sections below describe the earlier, general flow still used by other sports.

# Events -> Games + Tournament Stages — backend changelog

Everything below is in the `events` Django app (kept as the internal app
label/folder name — see "Why the app folder is still called `events`"
at the bottom). Validated with `manage.py check`, a full `makemigrations`
+ `migrate` against a clean sqlite DB, the existing test suite, and an
end-to-end API smoke test (game -> team -> bracket -> sub-tournaments ->
scheduled match -> ball-by-ball scoring -> completed -> standings ->
auto-seeded semifinal -> district leaderboard). None of that is in this
zip — it was a throwaway local check, not something you need to run.

## 1. Rename: Event -> Game

- Model `Event` -> `Game`. Field `event_type` -> `game_type`,
  `event_date` -> `game_date`, `event_time` -> `game_time`.
- The `event` FK on `Team`, `Match`, `ChallengeRequest`, `Tournament` ->
  `game`.
- **Non-destructive**: `events/migrations/0013_rename_event_to_game.py`
  uses `RenameModel`/`RenameField`/`AlterUniqueTogether` only — Postgres
  renames the table/columns in place. No data is dropped. (Do **not**
  regenerate this migration with `makemigrations` — in non-interactive
  mode Django can't ask "did you rename this?" and will instead propose
  `DeleteModel(Event)` + `CreateModel(Game)`, which WOULD drop every
  existing game/team/match/challenge row. This file must stay
  hand-written as-is.)
- API: `/api/games/...` is now the primary prefix. `/api/events/...` is
  kept pointed at the exact same URLs as a compatibility alias (see
  `core/urls.py`) so nothing breaks before the frontend is repointed.

## 2. Tournament stages + sub-tournaments (`events/models.py`)

`Tournament.stage` is now one of `initial_match` / `semi_final` /
`final`, plus `Tournament.parent` (self-FK) and `Tournament.overs_limit`.

- An **Initial Match bracket** is a top-level `Tournament`
  (`stage=initial_match`, no parent).
- `POST /api/games/tournaments/<bracket_id>/sub_tournaments/` creates
  named children under it — `{"count": 3, "prefix": "demo"}` ->
  demo1/demo2/demo3, or pass `"names": [...]` directly. Each one is a
  `Tournament` with `parent=<bracket>`.
- `POST /api/games/tournaments/<id>/schedule_match/` fixtures two teams
  directly under any tournament (bracket, sub-tournament, semi, final) —
  `{"team_a": id, "team_b": id, "venue": "..."}` — this is the admin-set
  bracket fixture, separate from the existing peer-to-peer
  ChallengeRequest flow (which still works exactly as before, unchanged).
- `GET /api/games/tournaments/<id>/standings/` — the points table
  (points + Net Run Rate), rolled up to the nearest Initial Match bracket
  ancestor (`Tournament.bracket`) regardless of which sub-tournament or
  match `id` you pass in.
- `POST /api/games/tournaments/<bracket_id>/seed_next_stage/` — reads
  that bracket's standings (sorted by points then NRR), pairs the top N
  1-vs-last/2-vs-2nd-last, and creates a new `Tournament`
  (`stage=semi_final`, `parent=<bracket>`) with those matches already
  scheduled. Venue/date/time for the new stage are **not** inherited —
  pass them in the request (`"venue": "..."`), matching "the leader
  chooses the venue for the semifinal/final." Call it again on a
  completed semifinal bracket to seed the final the same way.
- New model `TournamentStanding` (points, NRR inputs, one row per
  team per bracket) is updated automatically whenever a match under a
  tournament completes — see `cricket.record_standings()`, called from
  both `MatchCompleteView` and the auto-complete-on-chase path in
  `MatchCricketBallView`.

## 3. Area/district-wise ranking (independent of venue)

- `Team.district` and `TeamMember.district` — both FKs to your existing
  `geo.District` (no new location hierarchy invented).
  - `Team.district` auto-fills from the team leader's own registered
    `geo.Area` at team-creation time (`TeamCreateSerializer.create`),
    but can be set explicitly (a team can represent a district other
    than the leader's own).
  - `TeamMember.district` — "ask the player's place": optional
    `"district": <id>` on each entry in
    `POST /teams/<id>/add_members/`'s `members` list. Falls back to the
    player's own `user.area.district` for display
    (`TeamMemberSerializer.district_name`) when not set explicitly.
- `GET /api/games/games/<id>/leaderboard/?group_by=district` — same
  ranking as before, bucketed by `Team.district` instead of one flat
  list. Without the param, behaves exactly as it did before.

## 4. Ball-by-ball cricket flow (`events/cricket.py`)

Striker/non-striker/bowler are now **derived by replaying history**
(`compute_current_state`) instead of being separately mutated fields —
this is what makes the two new rules work correctly *and* keeps "undo =
pop the last ball" trustworthy (reverting a wicket correctly restores
the batsman who was there before, reverting the last ball of an over
correctly un-swaps the ends, etc. — this was verified with a standalone
scripted test, not just read through).

- **Strike rotation**: automatic on odd runs (1, 3) off the bat or a
  bye/leg-bye, and again at the end of every over. The frontend no
  longer needs to send `striker` on every ball.
- **Over-end bowler change**: when an over completes,
  `cricket.summarize()` returns `awaiting_new_over_bowler: true` and
  `bowler: null` for that innings. The next `POST .../cricket/ball/`
  call must include a `bowler` different from `last_over_bowler`, or it
  returns 400 with a clear message — enforces "the bowler who just
  finished an over can't bowl the next one."
- `POST /matches/<id>/cricket/ball/` request shape changed slightly:
  `event` (the ball code — unrelated to the Game/Tournament naming,
  kept as `event` on purpose, see the comment in
  `MatchCricketBallView`), optional `bowler` (required at over-start),
  optional `out_batsman`, optional `new_batsman` (who's walking in after
  a wicket). `striker`/`batsman` are no longer accepted — they're
  derived, not client-supplied.

## 5. What's unchanged

The peer-to-peer Team Challenge flow (create team -> add members ->
accept invites -> challenger picks umpire -> challenge -> opponent
accept/reject -> admin approve -> Match), squad composition rules (11
Players + 4 Substitutes + 1 Umpire + 1 Score Card Mentor), notifications,
and every other app (`accounts`, `geo`, `hierarchy`, `tickets`,
`referrals`, `services`, `work_org`, `skill_chat`, `esevai`) are
untouched.

## Why the app folder is still called `events`

Renaming the Django app package itself (the `events/` folder and its
`app_label`) would mean rewriting every historical migration's app
reference and the cross-app FK in
`notifications/models.py:Notification.challenge_request` (which points
at `'events.ChallengeRequest'` — that string is the app label, and is
untouched by this update). That's a much higher-risk change for zero
user-facing benefit, since the API prefix, model names, and field names
(the things actually visible to the frontend and to you) are already
fully renamed. If you do want the folder/app_label renamed too later,
it's doable but needs its own careful migration pass — happy to do that
as a separate step.

## Not in this backend change (frontend follow-up)

- `admin-v2l` / `user-v2l` file renames (`api/events.ts` ->
  `api/games.ts`, `AdminEventsPage` -> `AdminGamesPage`, etc.) and
  updated "Events" -> "Games" labels.
- The actual Initial Match / Semi Final / Final admin UI (stage picker,
  sub-tournament creation form, standings table, "Seed Next Stage"
  button) — the backend endpoints above are ready for it.
- The Cricbuzz-style scorecard rendering (batter R/B/4s/6s/SR table,
  bowler figures, fall of wickets) on the user-side Live Score page —
  `cricket.summarize()` already returns everything needed for it
  (`batsmen`, `bowlers`, `score_string`, `required_run_rate`, etc.), it
  just isn't laid out that way in `LiveScorePage.tsx` yet.
- The "ask the player's place" input on the Add Members dialog (backend
  accepts `district` per member already — see section 3).

`/api/events/...` continuing to work as an alias means none of the
above is urgent for things to keep functioning — it's a matter of when
you want the new tournament-stage UI and the rename to actually show up
on screen.
