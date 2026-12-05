from django.urls import path
from .views import (
    DepartmentListCreateView, DepartmentDetailView,
    ServiceListCreateView, ServiceDetailView,
)

urlpatterns = [
    path('departments/', DepartmentListCreateView.as_view(), name='department-list'),
    path('departments/<int:pk>/', DepartmentDetailView.as_view(), name='department-detail'),
    path('services/', ServiceListCreateView.as_view(), name='service-list'),
    path('services/<int:pk>/', ServiceDetailView.as_view(), name='service-detail'),
]
