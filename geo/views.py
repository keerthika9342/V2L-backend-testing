from rest_framework import generics, status, views
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from accounts.permissions import IsAdmin
from django.db.models import ProtectedError
from .models import Country, State, District, Area, RevenueDivision, Taluk, Village, CricketZone
from .serializers import (
    CountrySerializer, StateSerializer, DistrictSerializer,
    AreaSerializer, AreaMapSerializer, RevenueDivisionSerializer, TalukSerializer, VillageSerializer,
    CricketZoneSerializer,
)


# ── Country ──────────────────────────────────────────────────────────────────

class CountryListCreateView(generics.ListCreateAPIView):
    serializer_class = CountrySerializer
    queryset = Country.objects.all()

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


class CountryDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CountrySerializer
    queryset = Country.objects.all()

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


# ── State ─────────────────────────────────────────────────────────────────────

class StateListCreateView(generics.ListCreateAPIView):
    serializer_class = StateSerializer

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_queryset(self):
        qs = State.objects.select_related('country')
        country = self.request.query_params.get('country')
        if country:
            qs = qs.filter(country=country)
        return qs


class StateDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = StateSerializer
    queryset = State.objects.select_related('country')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


# ── District ──────────────────────────────────────────────────────────────────

class DistrictListCreateView(generics.ListCreateAPIView):
    serializer_class = DistrictSerializer

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_queryset(self):
        qs = District.objects.select_related('state__country')
        state = self.request.query_params.get('state')
        if state:
            qs = qs.filter(state=state)
        return qs


class DistrictDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DistrictSerializer
    queryset = District.objects.select_related('state__country')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


# ── Area ──────────────────────────────────────────────────────────────────────

class AreaListCreateView(generics.ListCreateAPIView):
    serializer_class = AreaSerializer

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_queryset(self):
        qs = Area.objects.select_related('district__state__country')
        district = self.request.query_params.get('district')
        state    = self.request.query_params.get('state')
        pin_code = self.request.query_params.get('pin_code')
        village = self.request.query_params.get('village')
        if district:
            qs = qs.filter(district=district)
        if village:
            qs = qs.filter(village_id=village)
        if state:
            qs = qs.filter(district__state=state)
        if pin_code:
            qs = qs.filter(pin_code=pin_code)
        return qs


class AreaDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AreaSerializer
    queryset = Area.objects.select_related('district__state__country')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


# Beneficiary-only resolver: reuse an existing Village Area or create a new one.
# A missing PIN is stored as NULL, never as a fabricated postal code.
class BeneficiaryAreaResolveView(views.APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request):
        from django.db import transaction
        village_id = request.data.get('village')
        name = request.data.get('name')
        if not isinstance(name, str) or not name.strip():
            return Response({'name': ['Enter an area or street name.']}, status=status.HTTP_400_BAD_REQUEST)
        name = ' '.join(name.split())
        if len(name) > 100:
            return Response({'name': ['Area name must be 100 characters or fewer.']}, status=status.HTTP_400_BAD_REQUEST)
        try:
            village_id = int(village_id)
        except (TypeError, ValueError):
            return Response({'village': ['Select a valid village.']}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            # Lock a common parent to serialize concurrent area creation for this village.
            village = Village.objects.select_for_update().select_related(
                'taluk__revenue_division__district'
            ).filter(pk=village_id, is_active=True).first()
            if village is None:
                return Response({'village': ['Village not found.']}, status=status.HTTP_400_BAD_REQUEST)
            district_id = village.taluk.revenue_division.district_id
            existing = Area.objects.filter(
                village_id=village.pk, district_id=district_id, name__iexact=name
            ).order_by('-is_active', 'id').first()
            if existing:
                if not existing.is_active:
                    return Response({'name': ['This area exists but is inactive. Contact an administrator.']}, status=status.HTTP_400_BAD_REQUEST)
                return Response({'id': existing.pk, 'name': existing.name, 'created': False})
            area = Area.objects.create(
                village=village, district_id=district_id, name=name, pin_code=None
            )
        return Response({'id': area.pk, 'name': area.name, 'created': True}, status=status.HTTP_201_CREATED)


# ── PUBLIC: Area Map pins — no auth required ──────────────────────────────────

class AreaMapView(views.APIView):
    """
    GET /api/geo/map-pins/

    Returns active area locations and aggregate counts without personal details.

    Used by the landing page map — no authentication required.

    Optional query params:
      ?district=<id>   filter by district
      ?state=<id>      filter by state
    """
    permission_classes = [AllowAny]

    def get(self, request):
        qs = (
            Area.objects
            .filter(is_active=True, lat__isnull=False, lng__isnull=False)
            .select_related('district__state__country')
            .prefetch_related('users')
        )

        district = request.query_params.get('district')
        state    = request.query_params.get('state')
        if district:
            qs = qs.filter(district=district)
        if state:
            qs = qs.filter(district__state=state)

        serializer = AreaMapSerializer(
            qs, many=True, context={'request': request}
        )
        return Response(serializer.data)


class RevenueDivisionListCreateView(generics.ListCreateAPIView):
    serializer_class = RevenueDivisionSerializer
    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]
    def get_queryset(self):
        qs = RevenueDivision.objects.filter(is_active=True).select_related('district')
        district = self.request.query_params.get('district')
        return qs.filter(district_id=district) if district else qs

class TalukListCreateView(generics.ListCreateAPIView):
    serializer_class = TalukSerializer
    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]
    def get_queryset(self):
        qs = Taluk.objects.filter(is_active=True).select_related('revenue_division')
        division = self.request.query_params.get('revenue_division')
        return qs.filter(revenue_division_id=division) if division else qs

class VillageListCreateView(generics.ListCreateAPIView):
    serializer_class = VillageSerializer
    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]
    def get_queryset(self):
        qs = Village.objects.filter(is_active=True).select_related('taluk')
        taluk = self.request.query_params.get('taluk')
        return qs.filter(taluk_id=taluk) if taluk else qs


class _ProtectedGeoDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Edit/delete for the Division > Taluk > Village levels. Writes are admin only."""
    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {'detail': 'This record is still in use. Remove or move the records under it first, or mark it inactive.'},
                status=status.HTTP_400_BAD_REQUEST,
            )


class RevenueDivisionDetailView(_ProtectedGeoDetailView):
    serializer_class = RevenueDivisionSerializer
    queryset = RevenueDivision.objects.select_related('district')


class TalukDetailView(_ProtectedGeoDetailView):
    serializer_class = TalukSerializer
    queryset = Taluk.objects.select_related('revenue_division')


class VillageDetailView(_ProtectedGeoDetailView):
    serializer_class = VillageSerializer
    queryset = Village.objects.select_related('taluk')


class CricketZoneListCreateView(generics.ListCreateAPIView):
    """North / South / East / West zones used by the cricket ladder."""
    serializer_class = CricketZoneSerializer
    pagination_class = None
    queryset = CricketZone.objects.prefetch_related('districts').all()
    def get_permissions(self):
        return [IsAuthenticated()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]


class CricketZoneDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CricketZoneSerializer
    queryset = CricketZone.objects.prefetch_related('districts').all()
    def get_permissions(self):
        return [IsAuthenticated()] if self.request.method == 'GET' else [IsAuthenticated(), IsAdmin()]
