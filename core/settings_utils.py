from urllib.parse import parse_qs, urlparse

from decouple import config


class _DecoupleEnv:
    """Read OS environment variables first, then the .env file."""

    def get(self, key, default=None):
        return config(key, default=default)


def build_database_config(env=None):
    env = _DecoupleEnv() if env is None else env
    database_url = env.get('DATABASE_URL')

    if database_url:
        parsed = urlparse(database_url)
        database = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': parsed.path.lstrip('/') or env.get('DB_NAME'),
            'USER': parsed.username or env.get('DB_USER'),
            'PASSWORD': parsed.password or env.get('DB_PASSWORD'),
            'HOST': parsed.hostname or env.get('DB_HOST', 'localhost'),
            'PORT': str(parsed.port or env.get('DB_PORT', '5432')),
        }
        sslmode = parse_qs(parsed.query).get('sslmode')
        if sslmode:
            database['OPTIONS'] = {'sslmode': sslmode[0]}
        return database

    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env.get('DB_NAME'),
        'USER': env.get('DB_USER'),
        'PASSWORD': env.get('DB_PASSWORD'),
        'HOST': env.get('DB_HOST', 'localhost'),
        'PORT': env.get('DB_PORT', '5432'),
    }


def _normalize_list(raw_value, default_values=None):
    if raw_value is None:
        values = default_values or []
    else:
        values = raw_value.split(',')

    cleaned = []
    for value in values:
        item = value.strip()
        if item:
            cleaned.append(item)
    return cleaned


def get_allowed_hosts(env=None):
    env = _DecoupleEnv() if env is None else env
    hosts = _normalize_list(env.get('ALLOWED_HOSTS'), ['localhost', '127.0.0.1'])

    render_host = env.get('RENDER_EXTERNAL_HOSTNAME')
    if render_host and render_host not in hosts:
        hosts.append(render_host)

    return hosts


def get_cors_origins(env=None):
    env = _DecoupleEnv() if env is None else env
    origins = _normalize_list(
        env.get('CORS_ALLOWED_ORIGINS'),
        ['http://localhost:3000', 'http://localhost:3001'],
    )

    render_host = env.get('RENDER_EXTERNAL_HOSTNAME')
    if render_host:
        https_origin = f'https://{render_host}'
        if https_origin not in origins:
            origins.append(https_origin)

    return origins