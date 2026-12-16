from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase

from geo.models import Area, Country, District, State
from .utils import generate_referral_code


class ReferralCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        country = Country.objects.create(name='India', code='91')
        state = State.objects.create(country=country, name='Tamil Nadu', code='33')
        district = District.objects.create(state=state, name='District A', code='1')
        other_district = District.objects.create(state=state, name='District B', code='2')
        cls.no_pin_a = Area.objects.create(district=district, name='Area A', pin_code=None)
        cls.no_pin_b = Area.objects.create(district=district, name='Area B', pin_code=None)
        cls.pin_a = Area.objects.create(district=district, name='Area C', pin_code='600001')
        cls.pin_b = Area.objects.create(district=other_district, name='Area D', pin_code='600001')

    def create_member(self, area, number):
        with transaction.atomic():
            code, token = generate_referral_code('member', area)
            return get_user_model().objects.create_user(
                email=f'member{number}@example.com', mobile=f'900000{number:04d}',
                full_name='Test Member', role='member', area=area,
                referral_code=code, referral_token=token,
            )

    def test_null_pin_areas_get_distinct_codes(self):
        first = self.create_member(self.no_pin_a, 1)
        second = self.create_member(self.no_pin_b, 2)
        self.assertIn(f'_AREA{self.no_pin_a.pk}_M01', first.referral_code)
        self.assertIn(f'_AREA{self.no_pin_b.pk}_M01', second.referral_code)
        self.assertNotEqual(first.referral_code, second.referral_code)
        self.assertNotEqual(first.referral_token, second.referral_token)

    def test_same_pin_in_different_districts_skips_duplicate(self):
        first = self.create_member(self.pin_a, 1)
        second = self.create_member(self.pin_b, 2)
        self.assertTrue(first.referral_code.endswith('_600001_M01'))
        self.assertTrue(second.referral_code.endswith('_600001_M02'))

    def test_deleted_user_does_not_cause_duplicate(self):
        first = self.create_member(self.pin_a, 1)
        second = self.create_member(self.pin_a, 2)
        first.delete()
        third = self.create_member(self.pin_a, 3)
        self.assertTrue(second.referral_code.endswith('_M02'))
        self.assertTrue(third.referral_code.endswith('_M03'))

    def test_existing_null_pin_code_is_not_modified(self):
        from django.utils import timezone
        old_code = f"{timezone.localdate():%Y_%m_%d}_91_33_None_M01"
        old_user = get_user_model().objects.create_user(
            email='old@example.com', mobile='9000000099', full_name='Old Member',
            role='member', area=self.no_pin_a, referral_code=old_code,
        )
        new_user = self.create_member(self.no_pin_b, 1)
        old_user.refresh_from_db()
        self.assertEqual(old_user.referral_code, old_code)
        self.assertNotEqual(new_user.referral_code, old_code)
