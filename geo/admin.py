from django.contrib import admin
from django.apps import apps

from .models import Country, State, District, Area, RevenueDivision, Taluk, Village


@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'is_active')
    search_fields = ('name', 'code')


@admin.register(State)
class StateAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'country', 'is_active')
    list_filter = ('country',)
    search_fields = ('name', 'code')


@admin.register(District)
class DistrictAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'state', 'is_active')
    list_filter = ('state__country', 'state')
    search_fields = ('name', 'code')


@admin.register(RevenueDivision)
class RevenueDivisionAdmin(admin.ModelAdmin):
    list_display = ('name', 'district', 'is_active')
    list_filter = ('district',)
    search_fields = ('name', 'district__name')


@admin.register(Taluk)
class TalukAdmin(admin.ModelAdmin):
    list_display = ('name', 'revenue_division', 'is_active')
    list_filter = ('revenue_division__district',)
    search_fields = ('name', 'revenue_division__name')


@admin.register(Village)
class VillageAdmin(admin.ModelAdmin):
    list_display = ('name', 'taluk', 'is_active')
    list_filter = ('taluk__revenue_division__district',)
    search_fields = ('name', 'taluk__name')


@admin.register(Area)
class AreaAdmin(admin.ModelAdmin):
    list_display = ('name', 'pin_code', 'district', 'village', 'is_active')
    list_filter = ('district__state', 'district')
    search_fields = ('name', 'pin_code')


# Older V2L backend versions do not contain CricketZone. Register the model
# only when it is installed, so a missing model cannot prevent Django startup.
CricketZone = apps.get_model('geo', 'CricketZone', require_ready=False) if any(
    model.__name__ == 'CricketZone' for model in apps.get_app_config('geo').get_models()
) else None
if CricketZone is not None and not admin.site.is_registered(CricketZone):
    admin.site.register(CricketZone)
