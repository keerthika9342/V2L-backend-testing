import csv
import hashlib
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from geo.models import State, District, RevenueDivision, Taluk, Village


class Command(BaseCommand):
    help = 'Import the supplied Tamil Nadu PDF reference; optionally filter by district. Preview by default.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--file',
            default=str(Path(__file__).resolve().parents[2] / 'tn_pdf_reference.csv'),
            help='Input CSV with district,revenue_division,taluk,village columns',
        )
        parser.add_argument('--district', help='Only import this existing district (case-insensitive)')
        parser.add_argument('--apply', action='store_true', help='Save changes; default is dry-run')

    def handle(self, *args, **opts):
        path = Path(opts['file'])
        if not path.is_file():
            raise CommandError(f'CSV missing: {path}')

        states = State.objects.filter(name__iexact='Tamil Nadu')
        if states.count() != 1:
            raise CommandError('Exactly one existing Tamil Nadu state is required')
        state = states.get()

        with path.open(newline='', encoding='utf-8-sig') as handle:
            reader = csv.DictReader(handle)
            required = {'district', 'revenue_division', 'taluk', 'village'}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise CommandError(f'CSV must contain columns: {", ".join(sorted(required))}')
            data = [{k: (row.get(k) or '').strip() for k in required} for row in reader]

        selected = (opts.get('district') or '').strip()
        if selected:
            matches = list(District.objects.filter(state=state, name__iexact=selected))
            if len(matches) != 1:
                raise CommandError(f'Expected one existing district named {selected!r}; found {len(matches)}')
            selected_db_district = matches[0]
            data = [row for row in data if row['district'].casefold() == selected.casefold()]
            if not data:
                raise CommandError(f'No CSV rows for district {selected!r}. No data changed.')
            districts = {selected.casefold(): selected_db_district}
        else:
            districts = {d.name.casefold(): d for d in District.objects.filter(state=state)}

        invalid = [idx for idx, r in enumerate(data, start=2)
                   if not r['district'] or not r['revenue_division'] or not r['taluk']]
        if invalid:
            raise CommandError(f'Missing district/division/taluk in CSV rows: {invalid[:20]}')

        missing = sorted({r['district'] for r in data if r['district'].casefold() not in districts})
        self.stdout.write(f'Rows selected: {len(data)}; Missing existing districts: {missing}')
        if missing:
            raise CommandError('Unmatched district names. Verify database aliases before import; no data changed.')

        existing_divisions = set(RevenueDivision.objects.filter(district__state=state).values_list('district_id', 'name'))
        existing_taluks = set(Taluk.objects.filter(revenue_division__district__state=state).values_list('revenue_division_id', 'name'))
        new_division_keys = {(districts[r['district'].casefold()].id, r['revenue_division']) for r in data}
        self.stdout.write(f'Distinct division references: {len(new_division_keys)}; new exact-name divisions: {len(new_division_keys - existing_divisions)}')
        self.stdout.write(f'Rows with village names: {sum(bool(r["village"]) for r in data)}')
        if not opts['apply']:
            self.stdout.write('DRY RUN. No data changed. Use --apply after checking the selected district and references.')
            return

        counts = {'divisions': 0, 'taluks': 0, 'villages': 0}
        with transaction.atomic():
            for row in data:
                district = districts[row['district'].casefold()]
                division, created = RevenueDivision.objects.get_or_create(district=district, name=row['revenue_division'])
                counts['divisions'] += int(created)
                taluk, created = Taluk.objects.get_or_create(revenue_division=division, name=row['taluk'])
                counts['taluks'] += int(created)
                if row['village']:
                    # Internal, deterministic import identifier. NOT an official government village code.
                    # DB schema from 0002_cricket_hierarchy requires Village.code (NOT NULL).
                    identity = f"{district.pk}|{division.pk}|{taluk.pk}|{row['village'].casefold()}"
                    internal_code = 'IMP-' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:20]
                    existing = Village.objects.filter(taluk=taluk, name=row['village']).first()
                    if existing is None:
                        # Refuse to assign the same internal identifier to a different village.
                        if Village.objects.filter(code=internal_code).exists():
                            raise CommandError(f'Generated code collision for {row["village"]!r}; transaction rolled back')
                        Village.objects.create(taluk=taluk, name=row['village'], code=internal_code)
                        counts['villages'] += 1

        self.stdout.write(self.style.SUCCESS(f'Import complete. New records: {counts}. Existing records kept.'))
