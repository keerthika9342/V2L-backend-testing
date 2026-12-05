"""Read-only by default. Seed only missing districts from Tamil Nadu government list.

Official reference: https://tamilnadu.s3waas.gov.in/
Codes generated for new records are internal IDs, NOT government district codes.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from geo.models import State, District, RevenueDivision, Taluk, Village

OFFICIAL = (
    'Ariyalur', 'Chengalpattu', 'Chennai', 'Coimbatore', 'Cuddalore',
    'Dharmapuri', 'Dindigul', 'Erode', 'Kallakurichi', 'Kancheepuram',
    'Kanniyakumari', 'Karur', 'Krishnagiri', 'Madurai', 'Mayiladuthurai',
    'Nagapattinam', 'Namakkal', 'Nilgiris', 'Perambalur', 'Pudukkottai',
    'Ramanathapuram', 'Ranipet', 'Salem', 'Sivaganga', 'Tenkasi',
    'Thanjavur', 'Theni', 'Thoothukudi', 'Tiruchirappalli', 'Tirunelveli',
    'Tirupathur', 'Tiruppur', 'Tiruvallur', 'Tiruvannamalai', 'Tiruvarur',
    'Vellore', 'Viluppuram', 'Virudhunagar',
)

# Existing spellings are retained to preserve database foreign keys and names.
ALIASES = {
    'kanniyakumari': {'kanyakumari'},
    'nilgiris': {'the nilgiris'},
    'pudukkottai': {'pudukottai'},
    'tirupathur': {'thirupathur'},
    'tiruvallur': {'thiruvallur'},
    'tiruchirappalli': {'thiruchirappalli'},
    'tiruvannamalai': {'thiruvannamalai'},
    'tiruvarur': {'thiruvarur'},
    'viluppuram': {'villupuram'},
    'thoothukudi': {'tuticorin'},
    'sivaganga': {'sivagangai'},
    'kancheepuram': {'kanchipuram', 'kanchipuram'},
    'ranipet': {'ranipettai'},
}

class Command(BaseCommand):
    help = 'Audit exactly 38 TN districts; --apply only inserts missing records, no UI or other state changes.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Insert missing official districts')

    def handle(self, *args, **opts):
        state_qs = State.objects.filter(name__iexact='Tamil Nadu', country__name__iexact='India')
        if state_qs.count() != 1:
            raise CommandError(f'Expected one India/Tamil Nadu state, found {state_qs.count()}')
        state = state_qs.get()
        existing = list(District.objects.filter(state=state))
        missing = []
        found = []
        duplicates = {}
        matched_ids = set()
        for name in OFFICIAL:
            acceptable = {name.casefold()} | ALIASES.get(name.casefold(), set())
            matches = [d for d in existing if d.name.strip().casefold() in acceptable]
            if len(matches) > 1:
                duplicates[name] = matches
            if matches:
                found.append(matches[0])
                matched_ids.update(d.id for d in matches)
            else:
                missing.append(name)

        self.stdout.write(f'Official districts: {len(OFFICIAL)}; matched names: {len(found)}; missing names: {len(missing)}')
        self.stdout.write(f'Missing districts: {missing}')
        inactive = [(d.id, d.name) for d in existing if d.id in matched_ids and not d.is_active]
        self.stdout.write(f'Inactive district records: {inactive}')
        unrecognized = [(d.id, d.name) for d in existing if d.id not in matched_ids]
        self.stdout.write(f'Unrecognized TN records (review manually): {unrecognized}')
        if duplicates:
            self.stdout.write(self.style.WARNING('Duplicate/aliased districts found (NO records have been modified):'))
            for name, rows in duplicates.items():
                self.stdout.write(f'  {name}: ' + ', '.join(
                    f'id={d.pk}, name={d.name!r}, code={d.code!r}, active={d.is_active}, '
                    f'divisions={d.revenue_divisions.count()}, areas={d.areas.count()}' for d in rows
                ))
            self.stdout.write('Review relationships and other foreign-key references before merging duplicates.')

        if not opts['apply']:
            self.stdout.write('Dry-run complete: no records changed.')
            return
        if duplicates:
            raise CommandError('Cannot insert while duplicate district identities exist; resolve after reviewing referenced data. No records changed.')
        if unrecognized:
            raise CommandError('Unrecognized districts exist; review before applying to avoid duplicates. No records changed.')
        with transaction.atomic():
            for name in missing:
                base = 'TNX'
                serial = 1
                while District.objects.filter(state=state, code=f'{base}{serial:03d}').exists():
                    serial += 1
                District.objects.create(state=state, name=name, code=f'{base}{serial:03d}')
        self.stdout.write(self.style.SUCCESS(f'Inserted {len(missing)} missing districts. Existing records untouched.'))
        self.stdout.write(f'Active official matches now: {sum(d.is_active for d in found) + len(missing)}/38')
        self.stdout.write('Division, taluk and village records are NOT fabricated; validate/import official hierarchy separately.')
