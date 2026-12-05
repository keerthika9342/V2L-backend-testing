from rest_framework import serializers
from .models import Country, State, District, Area, RevenueDivision, Taluk, Village, CricketZone


class CountrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = ('id', 'name', 'code', 'is_active', 'created_at')
        read_only_fields = ('id', 'created_at')


class StateSerializer(serializers.ModelSerializer):
    country_name = serializers.CharField(source='country.name', read_only=True)

    class Meta:
        model = State
        fields = ('id', 'country', 'country_name', 'name', 'code', 'is_active', 'created_at')
        read_only_fields = ('id', 'created_at')


class DistrictSerializer(serializers.ModelSerializer):
    state_name   = serializers.CharField(source='state.name', read_only=True)
    country_name = serializers.CharField(source='state.country.name', read_only=True)

    class Meta:
        model = District
        fields = ('id', 'state', 'state_name', 'country_name', 'name', 'code', 'is_active', 'created_at')
        read_only_fields = ('id', 'created_at')


class RevenueDivisionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RevenueDivision
        fields = ('id', 'district', 'name', 'is_active')

class TalukSerializer(serializers.ModelSerializer):
    class Meta:
        model = Taluk
        fields = ('id', 'revenue_division', 'name', 'is_active')

class VillageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Village
        fields = ('id', 'taluk', 'name', 'is_active')

class CricketZoneSerializer(serializers.ModelSerializer):
    """North / South / East / West cricket zone and the districts inside it."""
    district_names = serializers.SerializerMethodField()

    class Meta:
        model = CricketZone
        fields = ('id', 'name', 'districts', 'district_names', 'is_active')

    def get_district_names(self, obj):
        return [d.name for d in obj.districts.all()]

    def validate(self, attrs):
        # A district may sit in only ONE active zone, otherwise its teams
        # could not tell which regional pool they belong to.
        districts = attrs.get('districts')
        if districts is not None and attrs.get('is_active', getattr(self.instance, 'is_active', True)):
            clashes = []
            for district in districts:
                others = district.cricket_zones.filter(is_active=True)
                if self.instance is not None:
                    others = others.exclude(pk=self.instance.pk)
                if others.exists():
                    clashes.append(f'{district.name} (already in {others.first().name})')
            if clashes:
                raise serializers.ValidationError({'districts': 'Each district can be in only one zone: ' + ', '.join(clashes)})
        return attrs


class AreaSerializer(serializers.ModelSerializer):
    district_name = serializers.CharField(source='district.name', read_only=True)
    state_name    = serializers.CharField(source='district.state.name', read_only=True)
    state_code    = serializers.CharField(source='district.state.code', read_only=True)
    country_name  = serializers.CharField(source='district.state.country.name', read_only=True)
    country_code  = serializers.CharField(source='district.state.country.code', read_only=True)
    has_leader    = serializers.SerializerMethodField()

    class Meta:
        model = Area
        fields = (
            'id', 'district', 'village', 'district_name', 'state_name', 'state_code',
            'country_name', 'country_code', 'name', 'pin_code',
            'lat', 'lng',
            'is_active', 'has_leader', 'created_at'
        )
        read_only_fields = ('id', 'created_at')

    def validate(self, attrs):
        district = attrs.get('district', getattr(self.instance, 'district', None))
        village = attrs.get('village', getattr(self.instance, 'village', None))
        if village is not None and district is not None and village.taluk.revenue_division.district_id != district.pk:
            raise serializers.ValidationError({'village': 'Village does not belong to the selected district.'})
        return attrs

    def get_has_leader(self, obj):
        return obj.has_leader()


# ── Public map serializer — used by the landing page (no auth required) ───────

class AreaMapSerializer(serializers.ModelSerializer):
    area_id           = serializers.IntegerField(source='id', read_only=True)
    area_name         = serializers.CharField(source='name')
    leader_count      = serializers.SerializerMethodField()
    member_count      = serializers.SerializerMethodField()
    beneficiary_count = serializers.SerializerMethodField()

    class Meta:
        model = Area
        fields = (
            'area_id', 'area_name', 'pin_code',
            'lat', 'lng',
            'leader_count', 'member_count', 'beneficiary_count',
        )

    def get_leader_count(self, obj):
        return sum(1 for user in obj.users.all() if user.role == 'leader' and user.is_active)

    def get_member_count(self, obj):
        return sum(1 for user in obj.users.all() if user.role == 'member' and user.is_active)

    def get_beneficiary_count(self, obj):
        return sum(1 for user in obj.users.all() if user.role == 'beneficiary' and user.is_active)