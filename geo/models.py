from django.db import models


class Country(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, unique=True, help_text="e.g. 91 for India")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = 'Countries'
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.code})"


class State(models.Model):
    country = models.ForeignKey(Country, on_delete=models.CASCADE, related_name='states')
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=10, help_text="e.g. 33 for Tamil Nadu")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('country', 'code')
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.code}) — {self.country.name}"


class District(models.Model):
    state = models.ForeignKey(State, on_delete=models.CASCADE, related_name='districts')
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=10)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('state', 'code')
        ordering = ['name']

    def __str__(self):
        return f"{self.name} — {self.state.name}"


class Area(models.Model):
    district = models.ForeignKey(District, on_delete=models.CASCADE, related_name='areas')
    village = models.ForeignKey('Village', null=True, blank=True, on_delete=models.PROTECT, related_name='areas')
    name = models.CharField(max_length=100)
    pin_code = models.CharField(max_length=10, null=True, blank=True)
    # ── NEW: map coordinates (optional — admin fills these in Django admin or GeoPage)
    lat = models.DecimalField(
        max_digits=9, decimal_places=6,
        null=True, blank=True,
        help_text="Latitude (e.g. 13.085600)"
    )
    lng = models.DecimalField(
        max_digits=9, decimal_places=6,
        null=True, blank=True,
        help_text="Longitude (e.g. 80.209300)"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('district', 'pin_code')
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.pin_code})"

    @property
    def country_code(self):
        return self.district.state.country.code

    @property
    def state_code(self):
        return self.district.state.code

    def has_leader(self, leader_level=None):
        """Check if this area already has an active leader at the given level."""
        from hierarchy.models import LeaderProfile

        qs = LeaderProfile.objects.filter(user__area=self, is_active=True)
        if leader_level is not None:
            qs = qs.filter(leader_level=leader_level)
        return qs.exists()

class RevenueDivision(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    district = models.ForeignKey(District, on_delete=models.PROTECT, related_name='revenue_divisions')
    name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['district', 'name'], name='geo_uniq_division_district_name')]
        ordering = ['name']
    def __str__(self): return self.name

class Taluk(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    revenue_division = models.ForeignKey(RevenueDivision, on_delete=models.PROTECT, related_name='taluks')
    name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['revenue_division', 'name'], name='geo_uniq_taluk_division_name')]
        ordering = ['name']
    def __str__(self): return self.name

class Village(models.Model):
    code = models.CharField(max_length=30)
    created_at = models.DateTimeField(auto_now_add=True)
    taluk = models.ForeignKey(Taluk, on_delete=models.PROTECT, related_name='villages')
    name = models.CharField(max_length=180)
    is_active = models.BooleanField(default=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['taluk', 'name'], name='geo_uniq_village_taluk_name')]
        ordering = ['name']
    def __str__(self): return self.name

class CricketZone(models.Model):
    """Named cricket grouping; independent of the revenue hierarchy."""
    name = models.CharField(max_length=160, unique=True)
    districts = models.ManyToManyField(
        'District', blank=True, related_name='cricket_zones'
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name
