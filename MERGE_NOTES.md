# Merge notes: main + keerthi (backend)

Base: main (cookie + CSRF login, rate limits, upload checks, Docker, migrations, General/Self tickets, E-Sevai guide).
Added from keerthi: Games/cricket, Tamil Nadu geography, team notifications, safe_notify, referrer name/area, `mobile` in login response.

## Choices made (please review)
- Public map returns counts only (keerthi's version returned names, photos and mobile numbers without login).
- Leaders can NOT read other users' skill chats (keerthi allowed this within their area).
- DEVELOPMENT_MODE defaults to False (keerthi: True). Keerthi's tests need DEVELOPMENT_MODE=True.
- Restored the permission check on the "eligible users" list for events.
- Added team_players/, tournament_banners/, tournament_series_banners/ to public media.
- events/tests.py is main's version (keerthi's did not import).
- Not carried over: .env, one-off database repair scripts, migration_backup/.

## Database
New migrations: geo/0002, events/0004, notifications/0005. A database built from keerthi's local
(uncommitted) migrations will not match this history. Back it up and test on a copy first.
Existing teams get registration_status = "incomplete".

## Added while merging the admin app
- Indian mobile number validation when an admin creates a user (from keerthi's admin patch).
- Edit/delete endpoints for revenue divisions, taluks and villages (missing in both branches).
  Writes are admin only; deleting a record that is in use returns a 400 with a message.
