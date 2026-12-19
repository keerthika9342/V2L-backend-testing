from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase
from rest_framework_simplejwt.exceptions import TokenError

from core.email_validation import validate_registration_email


class RegistrationEmailTests(SimpleTestCase):
    def test_valid_public_addresses(self):
        for email in ('member@example.com', 'name+test@example.co.in', 'first.last@sub.example.org'):
            with self.subTest(email=email):
                validate_registration_email(email)

    def test_invalid_public_addresses(self):
        for email in ('abc', 'user@', 'user@gmail', 'a..b@example.com', 'a@-example.com',
                      'a@example.123', 'a@example.c', 'a b@example.com', 'a@@example.com',
                      'a@localhost', 'a'*65 + '@example.com'):
            with self.subTest(email=email), self.assertRaises(ValidationError):
                validate_registration_email(email)


class LogoutSessionTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.get('/api/auth/csrf/')
        self.csrf = self.client.cookies[settings.CSRF_COOKIE_NAME].value

    def logout(self, **headers):
        return self.client.post('/api/auth/logout/', data={}, content_type='application/json',
                                HTTP_X_CSRFTOKEN=self.csrf, **headers)

    def test_missing_refresh_is_idempotent(self):
        with patch('accounts.views.RefreshToken') as token:
            response = self.logout()
        token.assert_not_called()
        self.assertEqual(response.status_code, 200)
        for key in ('AUTH_COOKIE', 'REFRESH_COOKIE'):
            self.assertEqual(response.cookies[settings.SIMPLE_JWT[key]]['max-age'], 0)

    def test_invalid_refresh_clears_only_selected_portal(self):
        refresh_name = settings.SIMPLE_JWT['REFRESH_COOKIE'] + '_admin'
        self.client.cookies[refresh_name] = 'invalid'
        with patch('accounts.views.RefreshToken', side_effect=TokenError('expired')):
            response = self.logout(HTTP_X_V2L_PORTAL='admin')
        self.assertEqual(response.status_code, 200)
        for key in ('AUTH_COOKIE', 'REFRESH_COOKIE'):
            self.assertEqual(response.cookies[settings.SIMPLE_JWT[key] + '_admin']['max-age'], 0)
            self.assertNotIn(settings.SIMPLE_JWT[key], response.cookies)

    def test_valid_refresh_is_blacklisted(self):
        self.client.cookies[settings.SIMPLE_JWT['REFRESH_COOKIE']] = 'mock-refresh'
        with patch('accounts.views.RefreshToken') as token:
            response = self.logout()
        token.assert_called_once_with('mock-refresh')
        token.return_value.blacklist.assert_called_once_with()
        self.assertEqual(response.status_code, 200)

    def test_logout_still_requires_csrf(self):
        response = self.client.post('/api/auth/logout/', data={}, content_type='application/json')
        self.assertEqual(response.status_code, 403)
