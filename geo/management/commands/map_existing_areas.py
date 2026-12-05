"""Safe mappings from existing Area records to existing Village records.

Usage:
 python manage.py map_existing_areas --district Chennai --list
 python manage.py map_existing_areas --district Chennai --exact-names
 python manage.py map_existing_areas --district Chennai --exact-names --apply
 python manage.py map_existing_areas --area-id 45 --village-id 122
 python manage.py map_existing_areas --area-id 45 --village-id 122 --apply
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from geo.models import Area, Village


def norm(value):
    return ' '.join((value or '').strip().casefold().replace('-', ' ').split())


class Command(BaseCommand):
    help = 'Audit and safely map existing Areas to Villages; dry run by default.'

    def add_arguments(self, parser):
        parser.add_argument('--district', help='District name (used for listing or exact-name matching)')
        parser.add_argument('--list', action='store_true', help='List areas and village mapping in the district')
        parser.add_argument('--exact-names', action='store_true', help='Map only uniquely matching names in same district')
        parser.add_argument('--area-id', type=int)
        parser.add_argument('--village-id', type=int)
        parser.add_argument('--apply', action='store_true', help='Persist mapping, otherwise show preview')

    def handle(self, *args, **options):
        district = options['district']
        areas = Area.objects.select_related('district', 'village').order_by('district__name', 'name', 'id')
        if district:
            areas = areas.filter(district__name__iexact=district)
        if options['list']:
            for area in areas:
                self.stdout.write(f'{area.id} | {area.district.name} | {area.name} | village={area.village_id or "UNMAPPED"}')
            return
        if options['area_id'] is not None or options['village_id'] is not None:
            if options['area_id'] is None or options['village_id'] is None:
                raise CommandError('Specify both --area-id and --village-id')
            try:
                area = Area.objects.select_related('district').get(pk=options['area_id'])
                village = Village.objects.select_related('taluk__revenue_division__district').get(pk=options['village_id'])
            except (Area.DoesNotExist, Village.DoesNotExist):
                raise CommandError('Area or Village ID does not exist')
            if area.district_id != village.taluk.revenue_division.district_id:
                raise CommandError('Area and Village are from different districts')
            self.stdout.write(f'{area.id} {area.name} -> {village.id} {village.name}; previous={area.village_id}')
            if area.village_id not in (None, village.pk):
                raise CommandError('Area already mapped to another village. Review manually; no overwrite performed.')
            if options['apply']:
                with transaction.atomic():
                    area.village = village
                    area.full_clean()
                    area.save(update_fields=['village'])
                self.stdout.write(self.style.SUCCESS('Saved; existing Area ID retained'))
            else:
                self.stdout.write('DRY RUN — add --apply to persist')
            return
        if not options['exact_names']:
            raise CommandError('Use --list, --exact-names, or explicit --area-id and --village-id')
        if not district:
            raise CommandError('--exact-names requires --district to limit the operation')
        candidates = Village.objects.select_related('taluk__revenue_division__district').filter(
            taluk__revenue_division__district__name__iexact=district, is_active=True
        )
        by_name = {}
        for village in candidates:
            by_name.setdefault(norm(village.name), []).append(village)
        matched = skipped = already = 0
        for area in areas:
            if area.village_id:
                already += 1
                continue
            matches = by_name.get(norm(area.name), [])
            if len(matches) != 1:
                skipped += 1
                self.stdout.write(f'SKIP {area.id} {area.name}: {len(matches)} exact-name village matches')
                continue
            village = matches[0]
            self.stdout.write(f'MATCH Area {area.id} {area.name} -> Village {village.id} {village.name}')
            matched += 1
            if options['apply']:
                with transaction.atomic():
                    area.village_id = village.pk
                    area.full_clean()
                    area.save(update_fields=['village'])
        self.stdout.write(f'matches={matched}, skipped={skipped}, already_mapped={already}, applied={options["apply"]}')
        if not options['apply']:
            self.stdout.write('DRY RUN — use --apply after reviewing all matches')
