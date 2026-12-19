import re

from rest_framework import serializers
from core.email_validation import validate_registration_email
from django.contrib.auth import get_user_model
from .models import ReferralRequest, NavbarPermission
from geo.serializers import AreaSerializer

User = get_user_model()


class ReferralRequestCreateSerializer(serializers.ModelSerializer):
    """Used when a referred user submits their registration form."""
    email = serializers.EmailField(max_length=254, validators=[validate_registration_email])
    mobile = serializers.CharField(max_length=25, trim_whitespace=False)
    password = serializers.CharField(write_only=True, required=True)
    confirm_password = serializers.CharField(write_only=True, required=True)
    referrer_code = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = ReferralRequest
        fields = (
            'referrer_code', 'full_name', 'email', 'mobile',
            'password', 'confirm_password',
            'age', 'dob', 'gender', 'blood_group',
            'street', 'address', 'primary_contact',
            'profile_photo', 'id_proof',
        )

    def validate_profile_photo(self, value):
        from core.validators import validate_upload
        validate_upload(value)
        return value

    def validate_id_proof(self, value):
        from core.validators import validate_upload
        validate_upload(value)
        return value

    def validate(self, data):
        from referrals.utils import validate_referral_link
        if data['password'] != data['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})

        referrer, error = validate_referral_link(data['referrer_code'])
        if error:
            raise serializers.ValidationError({'referrer_code': error})

        data['referrer'] = referrer
        return data

    def validate_email(self, value):
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError('This email is already registered.')
        if ReferralRequest.objects.filter(email=value, status='pending').exists():
            raise serializers.ValidationError('A pending request with this email already exists.')
        return value

    def validate_mobile(self, value):
        if not re.fullmatch(r'[6-9][0-9]{9}', value):
            raise serializers.ValidationError('Enter a valid 10-digit Indian mobile number starting with 6, 7, 8 or 9.')
        if User.objects.filter(mobile=value).exists():
            raise serializers.ValidationError('This mobile number is already registered.')
        return value


class ReferralRequestListSerializer(serializers.ModelSerializer):
    """For leader/admin to view pending requests."""
    area_name = serializers.CharField(source='area.name', read_only=True)
    pin_code = serializers.CharField(source='area.pin_code', read_only=True)
    referrer_name = serializers.CharField(source='referrer.full_name', read_only=True)

    class Meta:
        model = ReferralRequest
        fields = (
            'id', 'full_name', 'email', 'mobile',
            'age', 'dob', 'gender', 'blood_group',
            'street', 'address', 'primary_contact',
            'profile_photo', 'id_proof',
            'referrer', 'referrer_name',
            'area', 'area_name', 'pin_code',
            'status', 'intended_role', 'rejection_reason',
            'created_at', 'updated_at',
        )
        read_only_fields = fields


class ReferralApproveSerializer(serializers.Serializer):
    intended_role = serializers.ChoiceField(choices=['leader', 'member', 'beneficiary'], required=True)


class ReferralRejectSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(required=True)


class NavbarPermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = NavbarPermission
        fields = ('id', 'role', 'tab_key', 'tab_label', 'can_view', 'can_create', 'can_edit', 'can_delete', 'updated_at')
        read_only_fields = ('id', 'updated_at')


# No recursive serializer — tree is built as plain dicts to avoid RecursionError
# Used only by ReferralTreeView which calls build_referral_tree() directly
pass  # placeholder — tree builder is in views.py