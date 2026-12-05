# Cricket points ladder — Village → Tamil Nadu State

One admin-created tournament per Cricket game. Teams play **challenge matches**, earn points, and climb:

```
Village → Taluk → Revenue Division → District → Zone (North/South/East/West) → Tamil Nadu State
```

The **top four teams at State level** are the result of the whole competition.

## How a team moves

* A team leader presses **Join the ladder**. The team starts at **Village** level with 0 points.
  Its place is read from `Team.team_leader → User.area → Area.village` (so the leader's profile needs a village).
* **Pools are derived from geography**: Village pool = same village; Taluk pool = every team on Taluk level in the same taluk;
  likewise Revenue Division and District; Zone pool = all teams on Zone level whose district belongs to the same zone;
  State pool = everyone on State level.
* Points **carry over** (running total). Each level has a target (defaults **10 / 20 / 30 / 40 / 50 / 60**,
  editable per tournament and must increase). Reaching a level's target moves the team up one level on the spot.
  If its district has no zone yet it waits at District level until the admin assigns one (then "Recalculate").
* The team with the most points (then wins, then NRR) ranks first. The first **N = 4** of a pool are the "top four".

## Challenges

| Challenger → Opponent | Ticket |
|---|---|
| top 4 → top 4 | none |
| top 4 → outside top 4 | none |
| outside top 4 → outside top 4 | none |
| **outside top 4 → top 4** | **1 ticket** |

* The opponent **accepts or declines** (decline is final; the challenger can send a new challenge later).
  Accepting creates the Match immediately — there is **no admin approval step**.
* A ticket is spent when the challenge is sent and **refunded** if it is declined, withdrawn, expires (72 h default) or
  the challenger is promoted meanwhile.
* Tickets are **unlimited for testing** (`ticket_limit = NULL`). Set a number in the admin tournament settings before deployment.
* **Double points**: if a team *outside* the top four beats a top-four team, it earns `win points × 2` (multiplier is configurable).
  A top-four win, or any other result, earns normal points. Applies at every level.
* **Rematch lock**: the same two teams cannot meet again for **30 days** (configurable), whoever challenges. Only matches that
  were actually scheduled/played count — declined or withdrawn challenges don't.
* One open challenge and one unplayed match per team at a time.

Points per result (default): win 2, tie 1, no result 1, loss 0 — editable.

## Admin (admin app → Games → Cricket)

Create the tournament (name, overs, level targets, top-N, ticket limit, upset multiplier, rematch days, points), then watch
Overview, Standings per level/pool, Challenges, Matches, **TN Top 4** (lock / reopen) and Settings. *Recalculate* re-applies the
targets after you change them or assign a zone. Geo → Cricket Zones edits the N/S/E/W districts.

## API (all under `/api/events/`)

| | |
|---|---|
| `POST tournament-series/` | create (Cricket → ladder; one per game) |
| `GET tournament-series/<id>/ladder/` | levels, targets, counts, rules |
| `GET .../ladder/standings/?level=&location=` | ranked pools |
| `GET .../ladder/entry/?team=<id>` | my level, rank, tickets, and every opponent with `can_challenge` + reason |
| `POST .../join/ {team}` | put the team on the ladder |
| `GET .../ladder/challenges/` | challenges (admin: all, leader: own) |
| `POST .../ladder/recalculate/` | admin: re-run promotions |
| `GET .../top-four/`, `POST .../finalize/ {reopen?}` | State top four |
| `POST challenge-requests/` `{challenger_team, opponent_team, event}` | send a challenge |
| `POST challenge-requests/<id>/accept|decline|withdraw/` | answer / withdraw |
| `POST matches/<id>/complete/` | finishing a match applies the points (idempotent) |

Legacy fixture/slot, Initial/Semi/Final, registration-approval and hierarchy-qualification endpoints are **removed or return 400
for Cricket**; other sports keep their original flow untouched.

## Seeders

```bash
python manage.py seed_tn_hierarchy        # 38 districts, 94 revenue divisions, 315 taluks, Chennai's 144 villages, N/S/E/W zones
python manage.py seed_cricket_ladder      # geography + tournament + a team pool on EVERY level + scenarios
python manage.py seed_cricket_ladder --reset --full-squads
```

The source list only contains villages for **Chennai**. Load the rest with `import_tn_cricket_locations <csv>`; until then the demo uses
one placeholder village in the first taluk of Coimbatore/Madurai/Cuddalore so every zone has teams.
The N/S/E/W district split is a default — change it in Geo → Cricket Zones. Demo logins use password `Test@1234`.

## Tests

```bash
python manage.py test events.test_cricket_ladder     # 53 tests, one per rule above
```
(`events/tests.py` is a pre-existing file that imports a class that no longer exists; it was already failing before this change.)

## Before production

* Set a real `ticket_limit` on the tournament.
* `DEVELOPMENT_MODE` in settings relaxes the squad rule (1 player is enough to challenge) — turn it off.
* Old tables/columns (fixtures, registrations, hierarchy fields on `TournamentSeries`) were kept; no destructive migration.

## Place-wise views and the finished-tournament seeder

* **User app → "My area" tab:** the team's road-map (Village → Taluk → Revenue Division → District → Zone → Tamil Nadu)
  and only the teams + players inside the area the team has reached. `GET /api/events/tournament-series/<id>/ladder/area/?team=<id>`
* **Admin → Cricket → "Places & Players" tab:** place tree with team/player counts and a filterable player table.
  `GET /api/events/tournament-series/<id>/ladder/places/` (admin only; filters `zone, district, revenue_division, taluk, village, team, level, q`).
* **Seed a finished tournament:**
  ```bash
  python manage.py seed_tn_hierarchy
  python manage.py seed_viluppuram --expect-villages 956      # optional: real Viluppuram villages
  python manage.py seed_cricket_ladder --reset --complete --skip-geo
  ```
  Every team gets a 17-member squad, Viluppuram teams are added in real villages, the Tamil Nadu State matches are
  played through the real challenge → accept → complete flow and the Tamil Nadu top four is locked.
  Re-running without `--reset` on a finished tournament changes nothing.

## Several tournaments, each with an optional prize

* The admin creates cricket tournaments **one after another**. A new one can be created only when the
  running one has its Tamil Nadu top four locked ("Finish" → new tournament). Each starts a fresh ladder
  (everyone at Village level, 0 points); teams join it from the user app.
* Every tournament has a **Prize / gift** switch (`prize_available`, `prize_title`, `prize_details`).
  Both apps show "Prize: …" or "No prize". A title is required when the prize is on.
* The user app shows the running tournament (else the latest) and lets players switch to finished ones.
* Run `python manage.py migrate` once (migration `events/0026_tournament_prize`).

## Checking every Tamil Nadu place

The admin "Places & Players" tree is built from the **geography**, not from the teams: all zones, districts,
revenue divisions, taluks and villages are listed (places with no team are greyed), each with its village,
team and player counts. Seed teams everywhere to check it all:

```bash
python manage.py seed_tn_hierarchy
python manage.py seed_viluppuram --expect-villages 956
python manage.py seed_cricket_ladder --reset --complete --all-places --skip-geo
```

`--all-places` adds one team + full squad in each of the 315 taluks. Real village data exists only for Chennai and
Viluppuram; a taluk without village data gets a clearly named "<taluk> (test village)" placeholder (removed by `--reset`).

## The full journey seeder (`--flow`)

```bash
python manage.py seed_cricket_ladder --reset --flow --skip-geo
```
4 teams in every one of the 315 taluks (2 villages x 2, real villages where the data exists), every level climbed by
played matches through the real points/promotion engine (10/20/30/40/50 pts carry over), the Tamil Nadu State matches
through the real challenge -> accept -> complete flow, the Tamil Nadu top four locked, and their players listed on the
TN Top 4 tab (admin and user apps). Match dates are back-dated so the one-month rematch lock does not block the seeded
season. Takes about 3 minutes.

## The seeder never touches your own tournaments

`seed_cricket_ladder` works in its own tournament named "Seeded Demo - Tamil Nadu Cricket". `--reset` removes only
that tournament, the demo teams (leaders `@test.com`) and the demo users. It also repairs a real tournament that an
older seeder version had locked or given the demo prize. The user app sends the tournament id with every challenge,
so several running tournaments never get mixed up.

## Speed: the Cricket page no longer downloads everything

* User app: Games list → Cricket → **tournament cards** (running first, with status, teams, prize) → open one.
* Opening Cricket now loads only the event and the user's own team (`GET /teams/?event=<id>&mine=1`) instead of every
  team, member, match and tournament of the game. The Games list uses `teams_count` on each event instead of
  downloading all teams.
* Matches: `GET /matches/?event=&series=&team=<id>&limit=30` (newest first, max 500).
* Standings: `?max_pools=40` caps the number of pools; the app asks for the user's own pool first.
* "My area" shows the full detail for small areas (village / taluk / division) and, for district / zone / Tamil Nadu,
  a per-area summary plus the user's own pool. On 1,260 teams: 3.4 MB → 28 KB.


## Area tournaments (4 levels: Village, Taluk, Revenue Division, District)

Each tournament is held over an AREA taken from the geography tables - never one village:

| Level | Held over | Who plays |
|---|---|---|
| Village Level | a Taluk | village teams of every village in the taluk (Padiri, Ongur, ... play each other) |
| Taluk Level | a Taluk | teams of that taluk (registered, or qualified from the Village Level) |
| Revenue Division Level | a Revenue Division | teams of that division |
| District Level | a District | teams of that district |

Flow: Team registration -> Admin approval -> Eligible teams -> Create matches (admin, or challenges) -> Play ->
Points table -> Top N qualify (Village -> Taluk -> Revenue Division -> District; District crowns the winners).
Everybody registered in a tournament is in ONE pool, whatever their village.
**Only the Village Level takes registrations.** Taluk, Revenue Division and District tournaments are entered by
qualifying from the level below (the previous tournament must be finalized: no open matches, points table locked).
A leader trying to register there gets `400 qualification_only`; only an admin can add a wildcard team by hand.
The series API exposes `qualification_only` so the apps hide the Register button on those levels.
Registrations show: Team Name, Tournament Level, District, Revenue Division, Taluk, Village.

Seed: `python manage.py seed_viluppuram_tournaments --reset`

## Villupuram sample data (`seed_villupuram_cricket`)

    python manage.py seed_villupuram_cricket --dry-run   # preview what is removed / built
    python manage.py seed_villupuram_cricket             # clean old demo data, build the championship (re-runnable)
    python manage.py seed_villupuram_cricket --reset     # rebuild this championship from scratch

Builds, on the real geography rows: 9 Village Level tournaments (one per taluk, 8 village teams each, 17-member
squads, round robin, top 4 qualify) -> 9 Taluk Level (winner qualifies) -> 2 Revenue Division Level (winner
qualifies) -> 1 District Level (best-of-three final, District Champion). Seeded users: `*@villupuram-cricket.in` / `Test@1234`.
