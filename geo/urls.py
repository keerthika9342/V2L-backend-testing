from django.urls import path
from .views import (
    CountryListCreateView, CountryDetailView,
    StateListCreateView, StateDetailView,
    DistrictListCreateView, DistrictDetailView,
    AreaListCreateView, AreaDetailView,
    RevenueDivisionListCreateView, TalukListCreateView, VillageListCreateView,
    CricketZoneListCreateView, CricketZoneDetailView,
    BeneficiaryAreaResolveView,
    RevenueDivisionDetailView, TalukDetailView, VillageDetailView,
    AreaMapView,                          # ← NEW public map endpoint
)

urlpatterns = [
    # Public map pins — landing page
    path('map-pins/', AreaMapView.as_view(), name='area-map-pins'),

    # Standard CRUD
    path('countries/', CountryListCreateView.as_view(), name='country-list'),
    path('countries/<int:pk>/', CountryDetailView.as_view(), name='country-detail'),
    path('states/', StateListCreateView.as_view(), name='state-list'),
    path('states/<int:pk>/', StateDetailView.as_view(), name='state-detail'),
    path('districts/', DistrictListCreateView.as_view(), name='district-list'),
    path('districts/<int:pk>/', DistrictDetailView.as_view(), name='district-detail'),
    path('cricket-zones/', CricketZoneListCreateView.as_view()),
    path('cricket-zones/<int:pk>/', CricketZoneDetailView.as_view()),
    path('revenue-divisions/', RevenueDivisionListCreateView.as_view()),
    path('revenue-divisions/<int:pk>/', RevenueDivisionDetailView.as_view()),
    path('taluks/', TalukListCreateView.as_view()),
    path('taluks/<int:pk>/', TalukDetailView.as_view()),
    path('villages/', VillageListCreateView.as_view()),
    path('villages/<int:pk>/', VillageDetailView.as_view()),
    path('areas/resolve-beneficiary/', BeneficiaryAreaResolveView.as_view(), name='beneficiary-area-resolve'),
    path('areas/', AreaListCreateView.as_view(), name='area-list'),
    path('areas/<int:pk>/', AreaDetailView.as_view(), name='area-detail'),
]