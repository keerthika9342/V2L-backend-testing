from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.middleware.csrf import CsrfViewMiddleware
from rest_framework_simplejwt.authentication import JWTAuthentication


class _ReasonCsrfMiddleware(CsrfViewMiddleware):
    """Return the CSRF failure reason as text instead of a response object."""

    def _reject(self, request, reason):
        return reason


class CookieJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        authorization = self.get_header(request)
        if authorization:
            return super().authenticate(request)

        raw_token = request.COOKIES.get(settings.SIMPLE_JWT['AUTH_COOKIE'])
        if not raw_token:
            return None

        self._enforce_csrf(request)
        validated_token = self.get_validated_token(raw_token)
        return self.get_user(validated_token), validated_token

    @staticmethod
    def _enforce_csrf(request):
        if request.method in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            return

        django_request = request._request
        check = _ReasonCsrfMiddleware(lambda _request: None)
        check.process_request(django_request)
        reason = check.process_view(django_request, lambda _request: None, (), {})
        if reason:
            raise PermissionDenied(f'CSRF validation failed: {reason}')
