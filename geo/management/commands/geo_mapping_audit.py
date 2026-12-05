from django.core.management.base import BaseCommand
from geo.models import District, RevenueDivision, Taluk, Village, Area
class Command(BaseCommand):
    def handle(self, *args, **kwargs):
        self.stdout.write(f'Districts: {District.objects.count()} | divisions: {RevenueDivision.objects.count()} | taluks: {Taluk.objects.count()} | villages: {Village.objects.count()}')
        self.stdout.write(f'Areas without village mapping: {Area.objects.filter(village__isnull=True).count()}')
        for a in Area.objects.filter(village__isnull=True).select_related('district'):
            self.stdout.write(f'UNMAPPED AREA id={a.pk} district={a.district.name} name={a.name} pin={a.pin_code}')
        for t in Taluk.objects.filter(villages__isnull=True).select_related('revenue_division__district').distinct():
            self.stdout.write(f'MISSING VILLAGE DATA: {t.revenue_division.district.name} / {t.revenue_division.name} / {t.name}')
