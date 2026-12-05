# V2L Backend

A Django REST Framework API powering the V2L (Village-to-Leader) community service platform. It handles authentication, hierarchical user management, referral-based onboarding, ticket lifecycle, service catalogue, geo-management, and async notifications.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Framework | Django 5.2 + Django REST Framework 3.15 |
| Auth | JWT via `djangorestframework-simplejwt` |
| Database | PostgreSQL (via `psycopg2-binary`) |
| Task Queue | Celery 5.3 |
| Broker / Cache | Redis 5 |
| File Processing | Pillow 10 |
| Config | `python-decouple` |
| CORS | `django-cors-headers` |

---

## Project Structure

```
V2L_backend/
├── core/               # Django project config (settings, urls, celery, wsgi/asgi)
├── accounts/           # Custom user model, auth, permissions
├── geo/                # Geographic hierarchy (Area etc.)
├── hierarchy/          # Leader levels, promotion, member transfer
├── referrals/          # Referral-based registration flow, navbar permissions
├── services/           # Department & Service catalogue (with SLA)
├── tickets/            # Ticket lifecycle, member requests, extensions, withdrawals
├── notifications/      # Notification models, Celery tasks
├── media/              # Uploaded files (proofs, profiles, ID docs)
├── requirements.txt
└── manage.py
```

---

## Domain Model Overview

### Users & Roles

Users have one of five roles: `super_admin`, `admin`, `leader`, `member`, `beneficiary`. Authentication is email + password with JWT tokens. Key fields include `referral_code`, `referral_token`, `referred_by` (self-FK), `star_count`, and `area` (geographic FK).

### Geo

The `geo` app defines geographic areas. Every user, ticket, and referral request is scoped to an `Area`.

### Hierarchy

Leaders are assigned to `LeaderLevel` (Street → Village → Taluk → …) with configurable `member_threshold`. When a leader's group reaches the threshold a `PromotionRequest` is created — the leader nominates a member, the parent leader approves, and a `MemberTransferLog` records the group split. Each level has granular `LeaderLevelPermission` per module.

### Referral Onboarding

New users can only join via a referral link. Clicking the link creates a `ReferralRequest` with all submitted profile data (stored hashed). The referrer (leader/member) reviews and approves or rejects. Approval creates the actual `User` account.

### Services

`Department` → `Service` with an `sla_days` field. Each ticket is linked to a service, and the SLA clock starts when a member accepts.

### Tickets

Full lifecycle:

```
pending_leader → pending_member → in_progress → pending_approval → resolved
                                                                  ↘ rejected / withdrawn
```

Supporting models: `TicketMemberRequest` (interest expression), `TicketExtensionRequest` (more time), `TicketWithdrawalRequest` (abandon with/without star penalty), `TicketProgressUpdate` (timestamped notes/attachments).

Beneficiaries rate resolved tickets (−5 to +5), which rolls up into `star_count` on the assigned member and `performance_stars` on all leaders above them.

### Notifications

Asynchronous Celery tasks send notifications at SLA day 2 (leader escalation) and day 4 (admin escalation).

---

## Setup & Running

### Prerequisites

- Python 3.11+
- PostgreSQL
- Redis

### Installation

```bash
cd V2L_backend
python -m venv venv
# Windows
venv\Scripts\activate
# macOS/Linux
source venv/bin/activate

pip install -r requirements.txt
```

### Environment Variables

Create a `.env` file in the project root:

```env
SECRET_KEY=your-secret-key
DEBUG=True
DATABASE_URL=postgres://user:password@localhost:5432/v2l_db
REDIS_URL=redis://localhost:6379/0
ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://localhost:5174
```

### Database

```bash
python manage.py migrate
python manage.py createsuperuser
```

### Seed Initial Data

```bash
# Set up default hierarchy levels
python manage.py setup_hierarchy

# Generate missing referral tokens for existing users
python manage.py generate_missing_tokens
```

### Run Development Server

```bash
python manage.py runserver
```

### Run Celery Worker

```bash
celery -A core worker -l info
```

### Run Celery Beat (scheduled tasks)

```bash
celery -A core beat -l info
```

---

## API Modules

| Prefix | App | Notes |
|---|---|---|
| `/api/accounts/` | accounts | Login, register, profile, user management |
| `/api/geo/` | geo | Area CRUD |
| `/api/hierarchy/` | hierarchy | Levels, leader profiles, promotions |
| `/api/referrals/` | referrals | Referral link, requests, navbar permissions |
| `/api/services/` | services | Departments, services |
| `/api/tickets/` | tickets | Ticket CRUD, member interest, extensions, withdrawals |
| `/api/notifications/` | notifications | Notification list & mark-read |

All endpoints (except login and referral link) require a JWT `Authorization: Bearer <token>` header. Role-based permissions are enforced via custom DRF permission classes in `accounts/permissions.py`.

---

## Media Files

Uploaded files are stored under `media/`:

- `profiles/` — approved user profile photos
- `id_proofs/` — approved user ID documents
- `pending_profiles/` — referral request photos (pre-approval)
- `pending_id_proofs/` — referral request ID docs (pre-approval)
- `ticket_proofs/` — original ticket evidence
- `resolution_proofs/` — member resolution evidence
- `ticket_progress/` — progress update attachments

---

## Key Management Commands

```bash
# Migrate database
python manage.py migrate

# Create a superuser
python manage.py createsuperuser
```

---

## Notes

- The `venv/` directory is included in the zip but should not be committed to version control. Add it to `.gitignore`.
- Payment fields (`payment_required`, `payment_completed`) are stubbed for future integration — currently tickets auto-publish unless a leader review step is configured.
- The `NavbarPermission` model allows admins to toggle UI tabs per role without code changes.
