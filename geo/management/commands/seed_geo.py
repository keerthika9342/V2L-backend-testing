"""
Seeds Country / State / District / Area — split out from seed_data.py's
_seed_geo() so geography can be seeded on its own. Same data, same logic.

Place at: geo/management/commands/seed_geo.py

Usage:
    python manage.py seed_geo
"""
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Seed Country / State / District / Area reference data'

    @transaction.atomic
    def handle(self, *args, **options):
        from geo.models import Country, State, District, Area

        self.stdout.write(self.style.MIGRATE_HEADING('\n=== Seeding Geo ===\n'))

        country, _ = Country.objects.get_or_create(
            code='91',
            defaults={'name': 'India', 'is_active': True},
        )
        self.stdout.write(f'  Country: {country.name}')

        state, _ = State.objects.get_or_create(
            country=country, code='33',
            defaults={'name': 'Tamil Nadu', 'is_active': True},
        )
        self.stdout.write(f'  State:   {state.name}')

        district, _ = District.objects.get_or_create(
            state=state, code='001',
            defaults={'name': 'Chennai', 'is_active': True},
        )
        self.stdout.write(f'  District: {district.name}')

        areas_data = [
            {'name': 'Anna Nagar',  'pin_code': '600040', 'lat': '13.085600', 'lng': '80.209300'},
            {'name': 'Velachery',   'pin_code': '600042', 'lat': '12.981600', 'lng': '80.220900'},
            {'name': 'T Nagar',     'pin_code': '600017', 'lat': '13.041600', 'lng': '80.233900'},
            {'name': 'Adyar',       'pin_code': '600020', 'lat': '13.001200', 'lng': '80.256500'},
            {'name': 'Porur',       'pin_code': '600116', 'lat': '13.037400', 'lng': '80.157200'},
            {'name': 'Chromepet',   'pin_code': '600044', 'lat': '12.951600', 'lng': '80.146200'},
        ]

        for ad in areas_data:
            area, created = Area.objects.get_or_create(
                district=district, pin_code=ad['pin_code'],
                defaults={
                    'name': ad['name'],
                    'lat':  ad['lat'],
                    'lng':  ad['lng'],
                    'is_active': True,
                },
            )
            if area.lat is None or area.lng is None:
                area.lat = ad['lat']
                area.lng = ad['lng']
                area.save(update_fields=['lat', 'lng'])
            self.stdout.write(f'  Area: {area.name} ({area.pin_code})')

        self.stdout.write(self.style.SUCCESS('Geo seed complete.'))
