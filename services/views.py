from rest_framework import generics
from rest_framework.permissions import IsAuthenticated, AllowAny
from accounts.permissions import IsAdmin
from .models import Department, Service
from .serializers import DepartmentSerializer, DepartmentLiteSerializer, ServiceSerializer


class DepartmentListCreateView(generics.ListCreateAPIView):
    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_serializer_class(self):
        if self.request.query_params.get('lite'):
            return DepartmentLiteSerializer
        return DepartmentSerializer

    def get_queryset(self):
        qs = Department.objects.prefetch_related('services')
        if self.request.query_params.get('active_only'):
            qs = qs.filter(is_active=True)
        return qs


class DepartmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DepartmentSerializer
    queryset = Department.objects.prefetch_related('services')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]


class ServiceListCreateView(generics.ListCreateAPIView):
    serializer_class = ServiceSerializer

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]

    def get_queryset(self):
        qs = Service.objects.select_related('department')
        dept = self.request.query_params.get('department')
        active = self.request.query_params.get('active_only')
        scope = self.request.query_params.get('scope')
        if dept:
            qs = qs.filter(department=dept)
        if active:
            qs = qs.filter(is_active=True)
        if scope in (Service.SCOPE_GENERAL, Service.SCOPE_SELF):
            qs = qs.filter(scope__in=[scope, Service.SCOPE_BOTH])
        return qs


class ServiceDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ServiceSerializer
    queryset = Service.objects.select_related('department')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated(), IsAdmin()]
