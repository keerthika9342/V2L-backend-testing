from django.conf import settings
from django.test import Client, SimpleTestCase


class AuthCookieConfigurationTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def test_refresh_cookie_covers_refresh_and_logout_routes(self):
        cookie_path = settings.SIMPLE_JWT['REFRESH_COOKIE_PATH']

        self.assertTrue('/api/auth/token/refresh/'.startswith(cookie_path))
        self.assertTrue('/api/auth/logout/'.startswith(cookie_path))

    def test_login_requires_csrf_token(self):
        response = self.client.post(
            '/api/auth/login/',
            data={},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)

        self.client.get('/api/auth/csrf/')
        csrf_token = self.client.cookies[settings.CSRF_COOKIE_NAME].value
        response = self.client.post(
            '/api/auth/login/',
            data={},
            content_type='application/json',
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(response.status_code, 400)
