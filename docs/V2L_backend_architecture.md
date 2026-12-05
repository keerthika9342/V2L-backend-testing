# V2L Backend — System Architecture

## Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                   V2L Backend                                   │
│         Django 5.2 + Django REST Framework 3.15                 │
│                    port :8000                                   │
└─────────────────────────────────────────────────────────────────┘
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Framework | Django 5.2 + Django REST Framework 3.15 |
| Language | Python 3.11+ |
| Auth | JWT via `djangorestframework-simplejwt` |
| Database | PostgreSQL (`psycopg2-binary`) |
| Task Queue | Celery 5.3 |
| Broker / Cache | Redis 5 |
| File Processing | Pillow 10 |
| Config | `python-decouple` |
| CORS | `django-cors-headers` |
| Filtering | `django-filter` |

---

## Folder Structure

```
V2L_backend/
├── core/                        # Project config
│   ├── settings.py
│   ├── urls.py
│   ├── celery.py
│   ├── wsgi.py
│   └── asgi.py
├── accounts/                    # Users & auth
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── urls.py
│   ├── permissions.py
│   └── management/commands/
│       ├── setup_hierarchy.py
│       └── generate_missing_tokens.py
├── geo/                         # Geographic areas
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── hierarchy/                   # Leader levels & promotions
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── referrals/                   # Referral onboarding
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── urls.py
│   ├── token_utils.py
│   └── utils.py
├── services/                    # Departments & services
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── tickets/                     # Ticket lifecycle
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   └── urls.py
├── notifications/               # Async notifications
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── urls.py
│   └── tasks.py                 # Celery tasks
├── media/                       # Uploaded files
│   ├── profiles/
│   ├── id_proofs/
│   ├── pending_profiles/
│   ├── pending_id_proofs/
│   ├── ticket_proofs/
│   ├── resolution_proofs/
│   └── ticket_progress/
├── requirements.txt
└── manage.py
```

---

## Architecture Layers

```
┌──────────────────────────────────────────────────────────────┐
│                        core/                                 │
│   settings · urls · celery.py · wsgi/asgi                    │
│   JWT (simplejwt) · CORS · django-filter                     │
└──────────────────────────────────────────────────────────────┘
                           │
          ┌────────────────┼─────────────────┐
          │                │                 │
          ▼                ▼                 ▼
┌──────────────┐  ┌──────────────┐  ┌────────────────┐
│   accounts   │  │     geo      │  │   hierarchy    │
│              │  │              │  │                │
│ Custom User  │  │ Area model   │  │ LeaderLevel    │
│ 5 roles      │  │ Scopes all   │  │ LeaderProfile  │
│ referral_code│  │ users &      │  │ PromotionReq   │
│ star_count   │  │ tickets      │  │ MemberTransfer │
└──────────────┘  └──────────────┘  └────────────────┘

┌──────────────┐  ┌──────────────┐  ┌────────────────┐  ┌──────────────────┐
│   referrals  │  │   services   │  │    tickets     │  │  notifications   │
│              │  │              │  │                │  │                  │
│ Referral-    │  │ Department   │  │ 7 statuses     │  │ Celery tasks     │
│ Request      │  │ Service +    │  │ MemberRequest  │  │ Day 2 → leader   │
│ pending →    │  │ sla_days     │  │ Extension      │  │ Day 4 → admin    │
│ approved     │  │ SLA clock    │  │ Withdrawal     │  │                  │
│ NavbarPerm   │  │ on accept    │  │ −5 to +5 stars │  │                  │
└──────────────┘  └──────────────┘  └────────────────┘  └──────────────────┘
```

---

## App Modules

### accounts
- Custom `User` model extending `AbstractBaseUser`
- 5 roles: `super_admin`, `admin`, `leader`, `member`, `beneficiary`
- Key fields: `email`, `mobile`, `referral_code`, `referral_token`, `referred_by` (self-FK), `star_count`, `tickets_rated`, `area` (FK to geo)
- JWT authentication via `simplejwt`
- Custom `UserManager` with `create_superuser`

### geo
- `Area` model as geographic scope
- Every `User`, `Ticket`, and `ReferralRequest` is scoped to an `Area`

### hierarchy
- `LeaderLevel` — configurable levels (Street → Village → Taluk → …) with `member_threshold`
- `LeaderLevelPermission` — granular module permissions per level
- `LeaderProfile` — extends User for leaders; holds `parent_leader`, `personal_stars`, `performance_stars`
- `PromotionRequest` — raised when group threshold is reached; nominee approved by parent leader
- `MemberTransferLog` — records group splits after promotion
- `TicketProgressUpdate` — timestamped notes/attachments on tickets

### referrals
- `ReferralRequest` — stores pending registration data (hashed password, profile photo, ID proof) until referrer approves
- `NavbarPermission` — admin-controlled tab visibility per role

### services
- `Department` — with unique `code`
- `Service` — belongs to department; has `sla_days` field that drives ticket SLA timer

### tickets
- `Ticket` — full lifecycle model with 7 statuses
- `TicketMemberRequest` — member expresses interest
- `TicketExtensionRequest` — member requests more time
- `TicketWithdrawalRequest` — member withdraws with/without star penalty
- Star rating: −5 to +5, rolls up to `star_count` on member and `performance_stars` on all leaders above

### notifications
- `tasks.py` — Celery tasks for SLA escalation
  - Day 2 after acceptance → notify leader
  - Day 4 after acceptance → notify admin

---

## Ticket Lifecycle

```
Beneficiary raises ticket
         │
         ▼
  [pending_leader]  ←── Leader publishes or rejects
         │
         ▼
  [pending_member]  ←── Members browse and express interest
         │                Leader/Beneficiary selects a member
         ▼
   [in_progress]   ←── SLA timer starts (service.sla_days)
         │                Member submits resolution proof
         ▼
[pending_approval] ←── Beneficiary reviews proof
         │
         ▼
    [resolved]     ←── Beneficiary rates member (−5 to +5 stars)

Side exits:
  [rejected]   — rejected by leader or admin
  [withdrawn]  — member withdraws (with/without star penalty)
```

---

## Referral Onboarding Flow

```
  Referrer shares link (/register?token=<referral_token>)
         │
         ▼
  New user fills multi-step form
         │
         ▼
  ReferralRequest created (status: pending)
         │
         ▼
  Referrer reviews in Referrals page
         │
    ┌────┴────┐
    ▼         ▼
 Approved   Rejected
    │
    ▼
  User account created → credentials sent
```

---

## Infrastructure

```
┌──────────────────┐    ORM     ┌──────────────────┐
│   Django API     │ ─────────► │   PostgreSQL      │
│   :8000          │            │                  │
│                  │  enqueue   │  All persistent  │
│                  │ ─────────► │  data            │
└──────────────────┘            └──────────────────┘
         │
         │ enqueue tasks
         ▼
┌──────────────────┐  dequeue  ┌──────────────────┐
│     Redis        │ ◄───────► │  Celery Worker   │
│                  │           │                  │
│  Celery broker   │           │  SLA escalation  │
│  Result backend  │           │  Celery Beat     │
│  :6379           │           │  (scheduler)     │
└──────────────────┘           └──────────────────┘
```

---

## API Endpoints

| Prefix | App | Description |
|---|---|---|
| `/api/accounts/` | accounts | Login, register, profile, user management |
| `/api/geo/` | geo | Area CRUD |
| `/api/hierarchy/` | hierarchy | Levels, leader profiles, promotions |
| `/api/referrals/` | referrals | Referral link, requests, navbar permissions |
| `/api/services/` | services | Departments, services |
| `/api/tickets/` | tickets | Ticket CRUD, member interest, extensions, withdrawals |
| `/api/notifications/` | notifications | Notification list and mark-read |

All endpoints (except login and referral link) require `Authorization: Bearer <token>`.

---

## Setup Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Apply migrations
python manage.py migrate

# Create superuser
python manage.py createsuperuser

# Seed hierarchy levels
python manage.py setup_hierarchy

# Generate missing referral tokens
python manage.py generate_missing_tokens

# Run server
python manage.py runserver

# Run Celery worker
celery -A core worker -l info

# Run Celery Beat
celery -A core beat -l info
```

---

## Environment Variables (.env)

```env
SECRET_KEY=your-secret-key
DEBUG=True
DATABASE_URL=postgres://user:password@localhost:5432/v2l_db
REDIS_URL=redis://localhost:6379/0
ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://localhost:5174
```
