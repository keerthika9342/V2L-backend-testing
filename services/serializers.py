from rest_framework import serializers
from .models import Department, Service


class ServiceSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source='department.name', read_only=True)
    department_code = serializers.CharField(source='department.code', read_only=True)

    class Meta:
        model = Service
        fields = (
            'id', 'department', 'department_name', 'department_code',
            'name', 'code', 'description', 'scope', 'sla_days', 'is_active', 'created_at'
        )
        read_only_fields = ('id', 'created_at')


class DepartmentSerializer(serializers.ModelSerializer):
    services = ServiceSerializer(many=True, read_only=True)

    class Meta:
        model = Department
        fields = ('id', 'name', 'code', 'description', 'is_active', 'created_at', 'services')
        read_only_fields = ('id', 'created_at')


class DepartmentLiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ('id', 'name', 'code', 'is_active')
