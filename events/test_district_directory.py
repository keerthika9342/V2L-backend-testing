from django.test import TestCase
from rest_framework.test import APIClient

from .ladder_testkit import get_or_make_village, make_admin, make_event, make_series


class DistrictDirectoryTest(TestCase):
    def test_same_name_taluks_and_legacy_villages_resolve_to_their_own_district(self):
        admin = make_admin()
        event = make_event(admin)
        client = APIClient()
        client.force_authenticate(admin)
        expected = {}
        for name in ('Villupuram', 'Chennai'):
            village = get_or_make_village(name, 'Central', 'North', name + ' Village')
            division = village.taluk.revenue_division
            for level, scope in [('district', {'district': division.district}),
                                 ('revenue_division', {'revenue_division': division}),
                                 ('taluk', {'taluk': village.taluk}), ('village', {'taluk': village.taluk}),
                                 ('village', {'village': village})]:
                series = make_series(event, name=name + level, new=True, hierarchy_level=level, **scope)
                expected[series.id] = (division.district_id, name)
        response = client.get('/api/events/tournament-series/', {'event': event.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({r['id']: (r['district_id'], r['district_name']) for r in response.data}, expected)
        response = client.get('/api/events/tournament-structure/', {'event': event.id, 'district': division.district_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['district']['name'], 'Chennai')
        self.assertEqual(expected[response.data['district_level']['id']][1], 'Chennai')
        url = '/api/events/tournament-structure/'
        self.assertEqual(client.get(url, {'district': 'bad'}).status_code, 400)
        self.assertEqual(client.get(url, {'district': 999999}).status_code, 404)
