# V2L — Voice2Leader Backend

## Stack
- Python 3.12 + Django 6 + PostgreSQL + Celery + Redis
- JWT auth via djangorestframework-simplejwt

## Setup

### 1. Create PostgreSQL DB
```sql
CREATE DATABASE v2l_db;
CREATE USER v2l_user;
\password v2l_user
GRANT ALL PRIVILEGES ON DATABASE v2l_db TO v2l_user;
ALTER DATABASE v2l_db OWNER TO v2l_user;
\c v2l_db
GRANT ALL ON SCHEMA public TO v2l_user;
```

### 2. Install dependencies
```bash
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure environment
Copy `.env.example` to `.env` and set unique random values for every secret. For Docker Compose, also copy the workspace-root `.env.example` to the workspace-root `.env` and set `DB_PASSWORD` to the same database password used here. Never commit either `.env` file.

Generate `SECRET_KEY` and `REFERRAL_SECRET_KEY` independently. Set `DB_HOST=db` in Compose, or `localhost` when running the backend directly.

#### Run the full stack with Docker Compose

From the workspace root, put `DB_PASSWORD` in the root `.env` file; it must match `DB_PASSWORD` in `V2L_backend/.env`. Then run:

```bash
docker compose up --build -d
docker compose ps
```

Compose runs migrations and collects static files before starting the backend. Local HTTP uses `SECURE_SSL_REDIRECT=False` and `SECURE_COOKIES=False` by default. For an HTTPS deployment, set both values to `True` in the workspace-root `.env` and configure the TLS-terminating proxy to forward `X-Forwarded-Proto: https`. Do not use `docker compose down -v` unless you intend to delete the PostgreSQL data volume.

### 4. Run migrations
```bash
python manage.py migrate
```

### 5. Create Super Admin (one-time only)
Set `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD` in your environment before running the command. Do not pass passwords as command-line arguments.
```bash
python manage.py seed_admin
```

Commands that create sample users require `SEED_USER_PASSWORD`; these values are not printed by the commands.

### 6. Run dev server
```bash
python manage.py runserver
```

### 7. Run Celery (separate terminal)
```bash
celery -A core worker -l info
celery -A core beat -l info
```

## Apps
- `accounts` — Custom User model, roles, star ratings
- `geo` — Country → State → District → Area hierarchy
- `referrals` — ReferralRequest, NavbarPermission
- `services` — Department → Service → SLA
- `tickets` — Full ticket lifecycle (all 4 cases)
- `notifications` — In-app notifications + Celery escalation tasks

## API base URL
`http://localhost:8000/api/`
