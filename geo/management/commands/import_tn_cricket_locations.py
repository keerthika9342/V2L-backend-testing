import csv
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from geo.models import Country, State, District, RevenueDivision, Taluk, Village

class Command(BaseCommand):
    help = 'Import verified Tamil Nadu hierarchy CSV: district,revenue_division,taluk,village[,village_code].'
    def add_arguments(self, parser):
        parser.add_argument('csv_path')

    @transaction.atomic
    def handle(self, *args, **opts):
        path = Path(opts['csv_path'])
        if not path.exists(): raise CommandError(f'File not found: {path}')
        india = Country.objects.filter(name__iexact='India').first()
        if not india:
            india = Country.objects.create(name='India', code='91')
        state = State.objects.filter(country=india, name__iexact='Tamil Nadu').first()
        if not state:
            state = State.objects.create(country=india, name='Tamil Nadu', code='33')
        count = 0
        with path.open(newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            required = {'district','revenue_division','taluk','village'}
            if not required.issubset(set(reader.fieldnames or [])):
                raise CommandError('CSV must contain district,revenue_division,taluk,village columns.')
            for row in reader:
                dname = row['district'].strip(); rname = row['revenue_division'].strip(); tname = row['taluk'].strip(); vname = row['village'].strip()
                if not all((dname,rname,tname,vname)): continue
                district = District.objects.filter(state=state, name__iexact=dname).first()
                if not district: raise CommandError(f'Unknown Tamil Nadu district: {dname}. Run seed_tn_hierarchy first or fix the CSV.')
                division, _ = RevenueDivision.objects.get_or_create(district=district, name=rname)
                taluk, _ = Taluk.objects.get_or_create(revenue_division=division, name=tname)
                Village.objects.update_or_create(taluk=taluk, name=vname, defaults={'code': (row.get('village_code') or '').strip()})
                count += 1
        self.stdout.write(self.style.SUCCESS(f'Imported {count} verified village hierarchy rows.'))
