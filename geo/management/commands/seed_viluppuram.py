"""Seed Viluppuram (Villupuram) district: District -> Revenue Division -> Taluk -> Revenue Village.

    python manage.py seed_viluppuram --file geo/data/viluppuram_villages.csv
    python manage.py seed_viluppuram --file ... --dry-run
    python manage.py seed_viluppuram --file ... --expect-villages 928

The village list is NOT invented: it comes from a CSV you extract from the
official Commissionerate of Revenue Administration register
(https://www.cra.tn.gov.in/tn_gvillages.pdf - columns District, Division, Taluk,
Firka, Villages) or from the LGD export.  See scripts/extract_viluppuram_from_cra_pdf.py.

CSV columns (header required):  taluk,village   (+ optional revenue_division, district)
The revenue division is worked out from the taluk when the column is absent.
The LGD "Village with sub-district" export is accepted as is: rows of other
districts are ignored and its headers ("Sub-District Name (In English)",
"Village Name (In English)", ...) are understood.

Safe to run many times: every row is get_or_create'd on the same unique keys the
models enforce (division per district, taluk per division, village per taluk).
Everything runs in ONE transaction; if the final counts do not match the expected
numbers nothing is saved (use --allow-mismatch to save anyway).
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from geo.management.commands.seed_tn_hierarchy import DISTRICT_ALIASES, village_code
from geo.models import Country, District, RevenueDivision, State, Taluk, Village

DISTRICT_NAME = 'Viluppuram'
DEFAULT_FILE = Path(__file__).resolve().parents[2] / 'data' / 'viluppuram_villages.csv'

# Official structure (project reference file / CRA): 2 divisions, 9 taluks.
STRUCTURE = {
    'Viluppuram': ['Viluppuram', 'Vanur', 'Vikkiravandi', 'Thiruvennainallur', 'Kandachipuram'],
    'Tindivanam': ['Tindivanam', 'Gingee', 'Marakkanam', 'Melmalaiyanur'],
}

# Spelling variants seen in government tables -> canonical name used above.
ALIASES = {
    'villupuram': 'Viluppuram', 'viluppuram': 'Viluppuram',
    'vikravandi': 'Vikkiravandi', 'vikkiravandi': 'Vikkiravandi',
    'tirukoilur': None,  # belongs to Kallakurichi district since 2019 - rejected below
    'tiruvennainallur': 'Thiruvennainallur', 'thiruvennainallur': 'Thiruvennainallur', 'tirunavalur': None,
    'melmalayanur': 'Melmalaiyanur', 'melmalaiyanur': 'Melmalaiyanur',
    'kandachipuram': 'Kandachipuram', 'kandacheepuram': 'Kandachipuram',
    'tindivanam': 'Tindivanam', 'thindivanam': 'Tindivanam',
    'gingee': 'Gingee', 'senji': 'Gingee', 'vanur': 'Vanur', 'marakkanam': 'Marakkanam',
}


def _key(text: str) -> str:
    return re.sub(r'[^a-z]', '', text.lower())


def canonical_taluk(raw: str) -> str:
    k = _key(raw)
    if k in ALIASES:
        if ALIASES[k] is None:
            raise CommandError(f'Taluk "{raw}" does not belong to Viluppuram district.')
        return ALIASES[k]
    for names in STRUCTURE.values():
        for n in names:
            if _key(n) == k:
                return n
    raise CommandError(f'Unknown taluk "{raw}" (if it is a new taluk, tell me and I will add it). Expected one of: {", ".join(n for v in STRUCTURE.values() for n in v)}.')


def canonical_division(raw: str) -> str:
    k = _key(raw)
    for name in STRUCTURE:
        if _key(name) == k or (k in ('villupuram', 'viluppuram') and name == 'Viluppuram'):
            return name
    raise CommandError(f'Unknown revenue division "{raw}". Expected: {", ".join(STRUCTURE)}.')


def clean_village(raw: str) -> str:
    return re.sub(r'\s+', ' ', raw).strip(' ,.;')


class Command(BaseCommand):
    help = 'Seed Viluppuram district (2 revenue divisions, 9 taluks, revenue villages) from a verified CSV.'

    def add_arguments(self, parser):
        parser.add_argument('--file', default=str(DEFAULT_FILE), help='CSV: revenue_division,taluk,village')
        parser.add_argument('--dry-run', action='store_true', help='Validate and report; save nothing.')
        parser.add_argument('--expect-divisions', type=int, default=2)
        parser.add_argument('--expect-taluks', type=int, default=9)
        parser.add_argument('--expect-villages', type=int, default=929,
                            help='Expected total (your target is 929; the CRA table lists 928).')
        parser.add_argument('--allow-mismatch', action='store_true', help='Save even if the counts differ.')
        parser.add_argument('--structure-only', action='store_true',
                            help='Seed only District -> 2 Revenue Divisions -> 9 Taluks (no villages, no file needed).')

    def _structure_only(self):
        with transaction.atomic():
            district = self._district(self._state())
            made = 0
            for division_name, taluks in STRUCTURE.items():
                division, new = RevenueDivision.objects.get_or_create(district=district, name=division_name)
                made += new
                for taluk_name in taluks:
                    _, new = Taluk.objects.get_or_create(revenue_division=division, name=taluk_name)
                    made += new
            divisions = RevenueDivision.objects.filter(district=district).count()
            taluks = Taluk.objects.filter(revenue_division__district=district).count()
            if (divisions, taluks) != (2, 9):
                raise CommandError(f'Found {divisions} divisions / {taluks} taluks, expected 2 / 9. Nothing saved.')
        self.stdout.write(self.style.SUCCESS(
            f'{district.name}: created {made} new row(s). Verified {divisions} revenue divisions, {taluks} taluks. Villages: not seeded.'))

    # ------------------------------------------------------------------
    def handle(self, *args, **opts):
        if opts['structure_only']:
            return self._structure_only()
        path = Path(opts['file'])
        if not path.is_file():
            raise CommandError(
                f'Village file not found: {path}\n'
                'Create it with scripts/extract_viluppuram_from_cra_pdf.py (see CRICKET_LADDER_FLOW / chat instructions).')
        rows = self._read(path)

        with transaction.atomic():
            state = self._state()
            district = self._district(state)
            made = {'divisions': 0, 'taluks': 0, 'villages': 0}
            for division_name, taluk_name, village_name in rows:
                division, new = RevenueDivision.objects.get_or_create(district=district, name=division_name)
                made['divisions'] += new
                taluk, new = Taluk.objects.get_or_create(revenue_division=division, name=taluk_name)
                made['taluks'] += new
                _, new = Village.objects.get_or_create(
                    taluk=taluk, name=village_name,
                    defaults={'code': village_code(DISTRICT_NAME, taluk_name, village_name)})
                made['villages'] += new

            totals = {
                'divisions': RevenueDivision.objects.filter(district=district).count(),
                'taluks': Taluk.objects.filter(revenue_division__district=district).count(),
                'villages': Village.objects.filter(taluk__revenue_division__district=district).count(),
            }
            self._report(district, made, totals)

            expected = {'divisions': opts['expect_divisions'], 'taluks': opts['expect_taluks'],
                        'villages': opts['expect_villages']}
            bad = {k: (totals[k], v) for k, v in expected.items() if totals[k] != v}
            if bad and not opts['allow_mismatch']:
                msg = '; '.join(f'{k}: found {a}, expected {b}' for k, (a, b) in bad.items())
                raise CommandError(f'Counts do not match ({msg}). Nothing was saved. '
                                   'Fix the CSV, or pass --expect-villages N / --allow-mismatch.')
            if opts['dry_run']:
                transaction.set_rollback(True)
                self.stdout.write(self.style.WARNING('DRY RUN - nothing saved.'))
                return
        self.stdout.write(self.style.SUCCESS(
            f'Verified: {totals["divisions"]} revenue divisions, {totals["taluks"]} taluks, {totals["villages"]} revenue villages.'))

    # ------------------------------------------------------------------
    def _read(self, path: Path):
        seen, rows, dupes = set(), [], 0
        with path.open(newline='', encoding='utf-8-sig') as fh:
            reader = csv.DictReader(fh)
            names = {
                'district name (in english)': 'district', 'district name': 'district',
                'sub-district name (in english)': 'taluk', 'sub district name': 'taluk', 'subdistrict name': 'taluk',
                'village name (in english)': 'village', 'village name': 'village',
            }
            fields = {f: names.get((f or '').strip().lower(), (f or '').strip().lower()) for f in (reader.fieldnames or [])}
            missing = {'taluk', 'village'} - set(fields.values())
            if missing:
                raise CommandError(f'CSV is missing column(s): {", ".join(sorted(missing))}')
            other_district = 0
            for n, raw_rec in enumerate(reader, start=2):
                rec = {fields[k]: (v or '').strip() for k, v in raw_rec.items() if k in fields}
                if not any(rec.values()):
                    continue
                district = rec.get('district')
                if district and _key(district) not in ('viluppuram', 'villupuram'):
                    other_district += 1
                    continue
                if not (rec.get('taluk') and rec.get('village')):
                    raise CommandError(f'Line {n}: taluk and village are both required.')
                taluk = canonical_taluk(rec['taluk'])
                division = canonical_division(rec['revenue_division']) if rec.get('revenue_division') else next(
                    d for d, names_ in STRUCTURE.items() if taluk in names_)
                if taluk not in STRUCTURE[division]:
                    raise CommandError(f'Line {n}: taluk {taluk} is not in revenue division {division}.')
                village = clean_village(rec['village'])
                key = (taluk, village.casefold())
                if key in seen:
                    dupes += 1
                    continue
                seen.add(key)
                rows.append((division, taluk, village))
        if other_district:
            self.stdout.write(f'Ignored {other_district} row(s) that belong to other districts.')
        if dupes:
            self.stdout.write(self.style.WARNING(f'Skipped {dupes} repeated village row(s) in the file.'))
        if not rows:
            raise CommandError('The CSV has no village rows.')
        return rows

    def _state(self):
        india = Country.objects.filter(name__iexact='India').first() or Country.objects.create(name='India', code='91')
        return (State.objects.filter(country=india, name__iexact='Tamil Nadu').first()
                or State.objects.create(country=india, name='Tamil Nadu', code='33'))

    def _district(self, state):
        for candidate in DISTRICT_ALIASES.get(DISTRICT_NAME, [DISTRICT_NAME]):
            found = District.objects.filter(state=state, name__iexact=candidate).first()
            if found:
                return found
        number = 37
        code = f'TN{number:02d}'
        while District.objects.filter(state=state, code=code).exists():
            number += 100
            code = f'TN{number:02d}'
        return District.objects.create(state=state, name=DISTRICT_NAME, code=code)

    def _report(self, district, made, totals):
        self.stdout.write(f'District: {district.name}')
        self.stdout.write(f'Created this run -> divisions: {made["divisions"]}, taluks: {made["taluks"]}, villages: {made["villages"]}')
        for division in RevenueDivision.objects.filter(district=district).order_by('name'):
            self.stdout.write(f'  {division.name}')
            for taluk in Taluk.objects.filter(revenue_division=division).order_by('name'):
                self.stdout.write(f'    {taluk.name:<20} {Village.objects.filter(taluk=taluk).count():>4} villages')
        self.stdout.write(f'Totals in database -> divisions: {totals["divisions"]}, taluks: {totals["taluks"]}, villages: {totals["villages"]}')
