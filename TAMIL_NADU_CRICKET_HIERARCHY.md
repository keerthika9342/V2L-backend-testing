# Tamil Nadu hierarchical Cricket tournaments

This feature extends the existing Cricket `TournamentSeries -> Tournament fixture -> Match -> Live Score` flow. It does not create duplicate Team, Match, or Player models.

## Hierarchy

Village -> Taluk -> Revenue Division -> District -> Zone -> Tamil Nadu State.

A team belongs to the hierarchy through its existing team leader profile:
`Team.team_leader -> User.area -> Area.village -> Taluk -> RevenueDivision -> District`.

The four Cricket zones are database records. District-to-zone membership is managed by an admin and is intentionally not hardcoded.

## Install / migrate

```bash
python manage.py migrate
python manage.py seed_tn_cricket_geo
```

The seed command creates/uses India + Tamil Nadu, seeds the 38 Tamil Nadu districts, creates the four empty configurable Cricket zones, and adds one verified smoke-test chain:
Tiruvannamalai -> Arni Revenue Division -> Polur Taluk -> ALAMPOONDI.

It intentionally does **not** invent the complete 94 Revenue Divisions / 317 Taluks / 16,744 Revenue Villages. Import a maintained government-verified CSV instead:

```bash
python manage.py import_tn_cricket_locations /path/to/verified_tn_hierarchy.csv
```

Required CSV columns:

```text
district,revenue_division,taluk,village,village_code
```

`village_code` is optional.

## Admin setup

1. Geo -> Cricket Zones: assign each Tamil Nadu district to North/South/East/West according to the competition's current admin policy.
2. Geo -> Revenue Divisions / Taluks / Villages: review/import hierarchy.
3. Geo -> Areas: map each existing Area to the corresponding official Cricket Village. This preserves the existing User/Area data model.
4. Games -> Cricket -> Tournaments: create higher-level target tournaments first or edit hierarchy settings afterwards.
5. Set hierarchy level/location, overs, qualification rule/count, and next tournament.
6. Pre-create enough match slots in every target tournament for automatically qualified teams.

## Qualification rules

- `champion`: promotion waits for a completed existing Final and uses the real winner.
- `points_table`: promotion waits until all matches in that tournament are complete and uses the configured top N standings.
- Higher-level registration is rejected unless an auditable `TournamentQualification` exists.
- `next_series` must be exactly one level above and must be the real geographic parent (Village->its Taluk, Taluk->its Revenue Division, Revenue Division->its District, District->its configured Zone, Zone->State).
- Promotion is idempotent. Re-running qualification does not duplicate a Team or qualification row.
- When the target tournament has an admin-created open fixture, the qualified existing Team is placed in it automatically. When the second qualified Team arrives, the existing Match model is created with the existing scoring flow.

## State champion

The State tournament continues to use the existing Semi Final / Final APIs and Cricket Live Score. Once its Final is completed, `TournamentSeriesSerializer.state_champion` exposes the actual winning Team as the Tamil Nadu State Cricket Champion.

## Main APIs added

- `GET/POST /api/geo/cricket-zones/`
- `GET/POST /api/geo/revenue-divisions/`
- `GET/POST /api/geo/taluks/`
- `GET/POST /api/geo/villages/`
- `GET/POST /api/events/tournament-series/<id>/qualification/`

Existing Tournament, Team, Match, Challenge, Live Score, Semi Final and Final APIs remain in use.

## Stage finalization and points (2026-10 update)

Hierarchical tournaments now separate **match completion** from **stage finalization**.
Completing the final scheduled match only changes the tournament to **Awaiting Finalization**. It does not promote teams by itself.

An authorized admin reviews the standings and finalizes the stage with:

```text
POST /api/events/tournament-series/<id>/finalize/
```

Finalization checks that all required matches are completed, that a next-level tournament exists (except State), and that enough valid qualifiers exist. The operation is transactional and idempotent. After finalization, progression/points settings and match-result edits for that series are locked.

A hierarchy tournament can configure:

- points for a win (new default: 2)
- points for a tie (new default: 1)
- points for no result (new default: 1)
- points for a loss (new default: 0)
- qualification count
- qualification mode (`points_table` or `champion`)
- tie-break order (default: Points -> Wins -> NRR -> Head-to-head)

The migration preserves the old V2L points behavior for existing tournament rows (3 for a win, 0 otherwise). New tournaments created by the updated Admin use the standard 2/1/1/0 defaults.

### Tournament statuses exposed to both apps

- Draft
- Registration Open
- Upcoming
- In Progress
- Awaiting Finalization
- Completed
- Qualified for Next Stage

### New API

- `GET /api/events/tournament-series/<id>/finalize/` — finalization readiness/progress
- `POST /api/events/tournament-series/<id>/finalize/` — explicitly finalize the stage

`GET /qualification/` can show ready candidates before finalization for admin review, but qualification records are created only after finalization.

## Test commands

After installing dependencies in the normal backend environment:

```bash
python manage.py migrate
python manage.py test events.test_tournament_hierarchy
```

The added tests cover configurable points, no automatic promotion before finalization, finalization blocking on incomplete matches, idempotent qualification, and wrong-village eligibility rejection.
