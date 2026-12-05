from django.core.management.base import BaseCommand, CommandError
from geo.models import Area, Village
class Command(BaseCommand):
    help = 'Safely assign an existing Area to an existing Village by IDs.'
    def add_arguments(self, p):
        p.add_argument('--area', type=int, required=True)
        p.add_argument('--village', type=int, required=True)
        p.add_argument('--apply', action='store_true')
    def handle(self, *args, **opts):
        try:
            area = Area.objects.select_related('district','village').get(pk=opts['area'])
            village = Village.objects.select_related('taluk__revenue_division__district').get(pk=opts['village'])
        except (Area.DoesNotExist, Village.DoesNotExist):
            raise CommandError('Area or Village ID not found')
        if area.district_id != village.taluk.revenue_division.district_id:
            raise CommandError('Village and Area belong to different districts')
        self.stdout.write(f'Area {area.pk} ({area.name}, {area.district.name}) -> Village {village.pk} ({village.name})')
        if area.village_id and area.village_id != village.pk:
            self.stdout.write(self.style.WARNING(f'Existing mapping Village ID: {area.village_id}; review carefully'))
        if opts['apply']:
            area.village=village
            area.full_clean()
            area.save(update_fields=['village'])
            self.stdout.write(self.style.SUCCESS('Area mapped; existing area ID and user links preserved'))
        else:
            self.stdout.write('Preview only; pass --apply to save')
