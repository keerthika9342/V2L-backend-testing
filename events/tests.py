from datetime import date, time

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from .models import Event, Team
from .views import EventAvailableUsersView


class EventAvailableUsersPermissionTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = EventAvailableUsersView.as_view()
        self.admin = User.objects.create_user(
            email='admin@example.com',
            password='test-only-password',
            full_name='Event Admin',
            mobile='8888888888',
            role='admin',
        )
        self.team_leader = User.objects.create_user(
            email='leader@example.com',
            password='test-only-password',
            full_name='Team Leader',
            mobile='9999999999',
            role='leader',
        )
        self.ordinary_user = User.objects.create_user(
            email='user@example.com',
            password='test-only-password',
            full_name='Ordinary User',
            mobile='7777777777',
            role='beneficiary',
        )
        self.event = Event.objects.create(
            name='Summer League',
            event_type='Cricket',
            event_date=date(2026, 8, 10),
            event_time=time(18, 0),
            venue='Main Ground',
            registration_start_date=date(2026, 7, 20),
            registration_end_date=date(2026, 8, 5),
            created_by=self.admin,
        )
        Team.objects.create(
            event=self.event,
            name='Leader Team',
            team_leader=self.team_leader,
        )

    def _get(self, user):
        request = self.factory.get(f'/api/events/events/{self.event.pk}/available_users/')
        force_authenticate(request, user=user)
        return self.view(request, pk=self.event.pk)

    def test_event_manager_can_view_eligible_users(self):
        response = self._get(self.admin)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_team_leader_can_view_eligible_users(self):
        response = self._get(self.team_leader)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_unrelated_user_cannot_view_eligible_users(self):
        response = self._get(self.ordinary_user)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
