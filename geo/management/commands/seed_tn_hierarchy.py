"""Seed the whole Tamil Nadu administrative hierarchy for the cricket ladder.

    python manage.py seed_tn_hierarchy              # everything
    python manage.py seed_tn_hierarchy --dry-run    # show counts, change nothing
    python manage.py seed_tn_hierarchy --district Chennai

What it creates (all idempotent — safe to run again):

* India -> Tamil Nadu
* the 38 districts
* every Revenue Division and Taluk of the 38 districts
* the Chennai revenue villages (the source file only lists villages for Chennai)
* the four cricket Zones — North, South, East, West — with every district
  assigned to exactly one of them (editable afterwards in Django admin or the
  admin app's Geo page; the ladder reads the assignment live)

Source: ``geo/data/tn_administrative_hierarchy.txt`` (District -> Revenue
Division -> Taluk -> Revenue Village).  Villages of the other 37 districts are
NOT in that file and are not invented: import them from the LGD export with
``import_tn_cricket_locations`` when you have it.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from geo.models import Country, CricketZone, District, RevenueDivision, State, Taluk, Village

DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'tn_administrative_hierarchy.txt'

# Other spellings used in the app's earlier seeds / databases.
DISTRICT_ALIASES = {
    'Kanniyakumari': ['Kanyakumari', 'Kanniyakumari'],
    'The Nilgiris': ['Nilgiris', 'The Nilgiris'],
    'Tiruchirappalli': ['Thiruchirappalli', 'Trichy', 'Tiruchirappalli'],
    'Tirupathur': ['Thirupathur', 'Tirupattur', 'Tirupathur'],
    'Tiruvarur': ['Thiruvarur', 'Tiruvarur'],
    'Kancheepuram': ['Kanchipuram', 'Kancheepuram'],
    'Viluppuram': ['Villupuram', 'Viluppuram'],
    'Thoothukudi': ['Tuticorin', 'Thoothukudi'],
}

# Default North / South / East / West split (admin-editable afterwards).
ZONES = {
    'North': ['Chennai', 'Tiruvallur', 'Kancheepuram', 'Chengalpattu', 'Ranipet', 'Vellore', 'Tirupathur',
              'Tiruvannamalai', 'Krishnagiri', 'Dharmapuri'],
    'East': ['Viluppuram', 'Kallakurichi', 'Cuddalore', 'Ariyalur', 'Perambalur', 'Mayiladuthurai',
             'Nagapattinam', 'Tiruvarur', 'Thanjavur', 'Tiruchirappalli'],
    'West': ['Coimbatore', 'Tiruppur', 'Erode', 'The Nilgiris', 'Salem', 'Namakkal', 'Karur', 'Dindigul'],
    'South': ['Madurai', 'Theni', 'Sivagangai', 'Virudhunagar', 'Ramanathapuram', 'Pudukkottai', 'Tirunelveli',
              'Tenkasi', 'Thoothukudi', 'Kanniyakumari'],
}

_KEYWORDS = ('Revenue Division:', 'Taluk:', 'Villages:')
_DISTRICT_RE = re.compile(r'^(\d{1,2})\.\s*District:\s*(.+)$')


def parse_hierarchy(text: str) -> list[dict]:
    """Parse the reference text into
    ``[{'number', 'name', 'divisions': [{'name', 'taluks': [{'name', 'villages': []}]}]}]``."""
    districts: list[dict] = []
    division = taluk = None
    collecting_villages = False
    buffer: list[str] = []

    def flush_villages():
        nonlocal buffer, collecting_villages
        if taluk is not None and buffer:
            joined = ' '.join(buffer)
            joined = re.sub(r'\s*Source:.*$', '', joined)          # page-footer text glued to the last village
            for name in (v.strip() for v in joined.split(',')):
                if name:
                    taluk['villages'].append(name)
        buffer, collecting_villages = [], False

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('Government sources and completeness'):
            break
        if not line or line.startswith('Administrative reference') or line.startswith('Village names for other'):
            continue
        match = _DISTRICT_RE.match(line)
        if match:
            flush_villages()
            district = {'number': int(match.group(1)), 'name': match.group(2).strip(), 'divisions': []}
            districts.append(district)
            division = taluk = None
            continue
        if not districts:
            continue                                                # still in the file header
        if line.startswith('Revenue Division:'):
            flush_villages()
            division = {'name': line.split(':', 1)[1].strip(), 'taluks': []}
            districts[-1]['divisions'].append(division)
            taluk = None
        elif line.startswith('Taluk:'):
            flush_villages()
            if division is None:
                raise CommandError(f'Taluk without a Revenue Division: {line!r}')
            taluk = {'name': line.split(':', 1)[1].strip(), 'villages': []}
            division['taluks'].append(taluk)
        elif line.startswith('Villages:'):
            flush_villages()
            collecting_villages = True
            buffer.append(line.split(':', 1)[1].strip())
        elif collecting_villages:
            buffer.append(line)                                     # a village list wrapped onto the next line
    flush_villages()
    return districts


def village_code(district: str, taluk: str, village: str) -> str:
    """Stable INTERNAL id (not an official LGD code)."""
    return 'TNV-' + hashlib.sha1(f'{district}|{taluk}|{village}'.casefold().encode()).hexdigest()[:12].upper()


class Command(BaseCommand):
    help = 'Seed Tamil Nadu: 38 districts, revenue divisions, taluks, Chennai villages and the N/S/E/W cricket zones.'

    def add_arguments(self, parser):
        parser.add_argument('--file', default=str(DATA_FILE), help='Reference text file to read.')
        parser.add_argument('--district', help='Only this district (name as in the file).')
        parser.add_argument('--dry-run', action='store_true', help='Parse and report; change nothing.')
        parser.add_argument('--skip-zones', action='store_true', help='Do not create / fill the N/S/E/W zones.')

    def handle(self, *args, **opts):
        path = Path(opts['file'])
        if not path.is_file():
            raise CommandError(f'Reference file not found: {path}')
        parsed = parse_hierarchy(path.read_text(encoding='utf-8'))
        if opts['district']:
            parsed = [d for d in parsed if d['name'].casefold() == opts['district'].casefold()]
            if not parsed:
                raise CommandError(f'District {opts["district"]!r} is not in the file.')

        n_div = sum(len(d['divisions']) for d in parsed)
        n_tal = sum(len(dv['taluks']) for d in parsed for dv in d['divisions'])
        n_vil = sum(len(t['villages']) for d in parsed for dv in d['divisions'] for t in dv['taluks'])
        self.stdout.write(f'Parsed {len(parsed)} districts, {n_div} revenue divisions, {n_tal} taluks, {n_vil} villages.')
        if opts['dry_run']:
            self.stdout.write('DRY RUN — nothing saved.')
            return

        with transaction.atomic():
            counts = self._seed(parsed)
            if not opts['skip_zones'] and not opts['district']:
                counts.update(self._seed_zones())
        self.stdout.write(self.style.SUCCESS('Done. ' + ', '.join(f'{k}: {v}' for k, v in counts.items())))

    # ── geography ────────────────────────────────────────────────────────
    def _state(self):
        india = Country.objects.filter(name__iexact='India').first() or Country.objects.create(name='India', code='91')
        return (State.objects.filter(country=india, name__iexact='Tamil Nadu').first()
                or State.objects.create(country=india, name='Tamil Nadu', code='33'))

    def _district(self, state, name, number):
        names = DISTRICT_ALIASES.get(name, [name])
        for candidate in names:
            found = District.objects.filter(state=state, name__iexact=candidate).first()
            if found:
                return found, False
        code = f'TN{number:02d}'
        while District.objects.filter(state=state, code=code).exists():
            number += 100
            code = f'TN{number:02d}'
        return District.objects.create(state=state, name=name, code=code), True

    def _seed(self, parsed):
        state = self._state()
        created = {'districts': 0, 'divisions': 0, 'taluks': 0, 'villages': 0}
        for d in parsed:
            district, new = self._district(state, d['name'], d['number'])
            created['districts'] += new
            for dv in d['divisions']:
                division, new = RevenueDivision.objects.get_or_create(district=district, name=dv['name'])
                created['divisions'] += new
                for t in dv['taluks']:
                    taluk, new = Taluk.objects.get_or_create(revenue_division=division, name=t['name'])
                    created['taluks'] += new
                    for v in t['villages']:
                        _, new = Village.objects.get_or_create(
                            taluk=taluk, name=v, defaults={'code': village_code(d['name'], t['name'], v)})
                        created['villages'] += new
        return created

    def _seed_zones(self):
        state = self._state()
        made = assigned = 0
        for zone_name, district_names in ZONES.items():
            zone = (CricketZone.objects.filter(name__iexact=f'{zone_name} Zone').first()
                    or CricketZone.objects.filter(name__iexact=zone_name).first())
            if zone is None:
                zone = CricketZone.objects.create(name=f'{zone_name} Zone')
                made += 1
            for name in district_names:
                district = self._find_district(state, name)
                if district is None:
                    continue
                # A district belongs to exactly ONE zone — only fill districts that have none yet,
                # so an admin's own re-assignment is never overwritten by re-running the seed.
                if not district.cricket_zones.exists():
                    zone.districts.add(district)
                    assigned += 1
        return {'zones': made, 'district_zone_links': assigned}

    def _find_district(self, state, name):
        for candidate in DISTRICT_ALIASES.get(name, [name]):
            found = District.objects.filter(state=state, name__iexact=candidate).first()
            if found:
                return found
        return None
