"""Populate the existing Geography tables for the beneficiary cascading picker.

The bundled reference has all 38 districts and division/taluk rows. It includes
only a partial Chennai village sample. Do not misrepresent it as a full registry.
"""
import csv
from pathlib import Path
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from geo.models import Country, State, District

REFERENCE = Path(__file__).resolve().parents[2] / 'tn_pdf_reference.csv'

class Command(BaseCommand):
    help = 'Seed 38 Tamil Nadu districts and import bundled division/taluk reference without modifying other modules.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Persist changes (otherwise preview only)')

    def handle(self, *args, **options):
        with REFERENCE.open(encoding='utf-8-sig', newline='') as f:
            names = sorted({r['district'].strip() for r in csv.DictReader(f)})
        if len(names) != 38:
            raise CommandError(f'Expected 38 Tamil Nadu districts; found {len(names)}')
        self.stdout.write(f'Bundled reference: {len(names)} districts. Village coverage outside Chennai is not complete.')
        if not options['apply']:
            self.stdout.write('DRY RUN: add --apply to import; no records changed.')
            return
        with transaction.atomic():
            country = Country.objects.filter(name__iexact='India').first()
            if country is None:
                country = Country.objects.create(name='India', code='91')
            state = State.objects.filter(country=country, name__iexact='Tamil Nadu').first()
            if state is None:
                state = State.objects.create(country=country, name='Tamil Nadu', code='33')
            # Normalize known historic spelling variants without changing an existing district ID.
            aliases = {'Kanniyakumari': 'Kanyakumari', 'The Nilgiris': 'Nilgiris',
                       'Tiruchirappalli': 'Thiruchirappalli', 'Tirupathur': 'Thirupathur',
                       'Tiruvallur': 'Thiruvallur', 'Viluppuram': 'Villupuram',
                       'Thoothukudi': 'Tuticorin'}
            for idx, name in enumerate(names, 1):
                matches = District.objects.filter(state=state, name__iexact=name)
                if not matches.exists() and name in aliases:
                    matches = District.objects.filter(state=state, name__iexact=aliases[name])
                if matches.count() > 1:
                    raise CommandError(f'Ambiguous district {name}; resolve duplicates manually.')
                if matches.exists():
                    district = matches.first()
                    if district.name != name:
                        district.name = name
                        district.save(update_fields=['name'])
                    if not district.is_active:
                        district.is_active = True
                        district.save(update_fields=['is_active'])
                else:
                    code = f'GB{idx:02d}'
                    if District.objects.filter(state=state, code=code).exists():
                        raise CommandError(f'District code {code} is occupied; resolve manually.')
                    District.objects.create(state=state, name=name, code=code)
            call_command('import_tn_pdf_hierarchy', apply=True)
        self.stdout.write(self.style.SUCCESS('Geography district/division/taluk reference imported. Import verified village and mapped-area data separately.'))
