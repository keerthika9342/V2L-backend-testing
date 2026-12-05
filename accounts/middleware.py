import hashlib

from django.core.cache import cache
from django.http import HttpResponse


class AdminLoginRateLimitMiddleware:
    failure_limit = 5
    lockout_seconds = 15 * 60

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _cache_key(request):
        username = request.POST.get('username', '').strip().lower()
        remote_addr = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip()
        if not remote_addr:
            remote_addr = request.META.get('REMOTE_ADDR', '')
        if not username or not remote_addr:
            return None
        identity = f'{remote_addr}:{username}'.encode()
        return f'admin-login-failures:{hashlib.sha256(identity).hexdigest()}'

    def __call__(self, request):
        login_post = request.path.rstrip('/') == '/admin/login' and request.method == 'POST'
        key = self._cache_key(request) if login_post else None
        if key is None:
            return self.get_response(request)
        if key and cache.get(key, 0) >= self.failure_limit:
            return HttpResponse('Too many failed login attempts. Try again later.', status=429)

        response = self.get_response(request)
        if key:
            if 200 <= response.status_code < 300:
                added = cache.add(key, 1, timeout=self.lockout_seconds)
                if not added:
                    cache.incr(key)
            elif 300 <= response.status_code < 400:
                cache.delete(key)
        return response
