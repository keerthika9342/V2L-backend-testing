import re

from rest_framework import serializers
from core.email_validation import validate_registration_email
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

User = get_user_model()


class UserLiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        # referral_code intentionally excluded — use referral_token in public contexts
        fields = ('id', 'full_name', 'role', 'referral_token', 'star_count', 'tickets_rated')


class UserProfileSerializer(serializers.ModelSerializer):
    area_name = serializers.CharField(source='area.name', read_only=True)
    pin_code = serializers.CharField(source='area.pin_code', read_only=True)
    district_name = serializers.CharField(source='area.district.name', read_only=True)
    state_name = serializers.CharField(source='area.district.state.name', read_only=True)
    country_name = serializers.CharField(source='area.district.state.country.name', read_only=True)
    referred_by_name = serializers.CharField(source='referred_by.full_name', read_only=True)
    referred_by_code = serializers.CharField(source='referred_by.referral_code', read_only=True)
    # Public token used in referral links (safe to expose)
    referral_token = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = (
            'id', 'email', 'mobile', 'full_name', 'role',
            'referral_code',   # real code — filtered in to_representation
            'referral_token',  # opaque token for links
            'age', 'dob', 'gender', 'blood_group', 'profile_photo', 'id_proof',
            'street', 'address', 'primary_contact',
            'area', 'area_name', 'pin_code', 'district_name', 'state_name', 'country_name',
            'referred_by', 'referred_by_name', 'referred_by_code',
            'is_active', 'inactive_reason', 'date_joined',
            'star_count', 'tickets_rated',
        )
        read_only_fields = (
            'id', 'email', 'role', 'referral_code', 'referral_token', 'referred_by',
            'referred_by_name', 'referred_by_code', 'is_active',
            'inactive_reason', 'date_joined', 'star_count', 'tickets_rated',
            'area', 'area_name', 'pin_code', 'district_name', 'state_name', 'country_name',
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        # Hide the real referral_code from everyone except super_admin
        if request and request.user.role != 'super_admin':
            data['referral_code'] = None
        return data


class UserProfileUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            'full_name', 'mobile', 'age', 'dob', 'gender',
            'blood_group', 'profile_photo', 'id_proof',
            'street', 'address', 'primary_contact',
        )

    def validate_profile_photo(self, value):
        from core.validators import validate_upload
        validate_upload(value, {'jpg', 'jpeg', 'png', 'webp'})
        return value

    def validate_id_proof(self, value):
        from core.validators import validate_upload
        validate_upload(value)
        return value


class AdminUserUpdateSerializer(serializers.ModelSerializer):
    from geo.models import Area

    area = serializers.PrimaryKeyRelatedField(queryset=Area.objects.all(), required=False, allow_null=True)
    leader_level_id = serializers.IntegerField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = User
        fields = (
            'full_name', 'mobile', 'age', 'dob', 'gender',
            'blood_group', 'profile_photo', 'id_proof',
            'street', 'address', 'primary_contact',
            'area', 'leader_level_id',
        )

    def update(self, instance, validated_data):
        leader_level_id = validated_data.pop('leader_level_id', None)
        area = validated_data.pop('area', serializers.empty)

        if area is not serializers.empty:
            instance.area = area

        instance = super().update(instance, validated_data)

        if leader_level_id is not None:
            if instance.role != 'leader':
                raise serializers.ValidationError({'leader_level_id': 'Leader level can only be set for leaders.'})
            from hierarchy.models import LeaderLevel, LeaderProfile
            try:
                leader_level = LeaderLevel.objects.get(pk=leader_level_id)
            except LeaderLevel.DoesNotExist:
                raise serializers.ValidationError({'leader_level_id': 'Leader level not found.'})

            profile, created = LeaderProfile.objects.get_or_create(user=instance, defaults={'leader_level': leader_level})
            if not created:
                profile.leader_level = leader_level
                profile.save(update_fields=['leader_level'])

        return instance

    def validate_profile_photo(self, value):
        from core.validators import validate_upload
        validate_upload(value, {'jpg', 'jpeg', 'png', 'webp'})
        return value

    def validate_id_proof(self, value):
        from core.validators import validate_upload
        validate_upload(value)
        return value


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True)
    new_password = serializers.CharField(required=True, validators=[validate_password])
    confirm_password = serializers.CharField(required=True)

    def validate(self, data):
        if data['new_password'] != data['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        return data


class CreateAdminSerializer(serializers.Serializer):
    """Used by Super Admin to create an Admin account."""
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254, validators=[validate_registration_email])
    mobile = serializers.CharField(max_length=25)
    password = serializers.CharField(write_only=True, validators=[validate_password])
    confirm_password = serializers.CharField(write_only=True)
    area = serializers.IntegerField(required=False, allow_null=True)
    age = serializers.IntegerField(required=False, allow_null=True)
    dob = serializers.DateField(required=False, allow_null=True)
    gender = serializers.ChoiceField(choices=['M', 'F', 'O'], required=False, allow_blank=True)
    blood_group = serializers.CharField(max_length=3, required=False, allow_blank=True)
    leader_level_id = serializers.IntegerField(required=False, allow_null=True)

    def validate(self, data):
        if data['password'] != data['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        return data

    def validate_email(self, value):
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError('This email is already registered.')
        return value

    def validate_mobile(self, value):
        digits = re.sub(r'\D', '', value or '')
        if digits.startswith('91') and len(digits) == 12:
            digits = digits[2:]
        if not re.fullmatch(r'[6-9]\d{9}', digits):
            raise serializers.ValidationError(
                'Enter a valid 10-digit Indian mobile number (e.g. 9876543210).'
            )
        if User.objects.filter(mobile=digits).exists():
            raise serializers.ValidationError('This mobile number is already registered.')
        return digits


class AdminUserListSerializer(serializers.ModelSerializer):
    area_name = serializers.CharField(source='area.name', read_only=True)
    pin_code = serializers.CharField(source='area.pin_code', read_only=True)
    referred_by_name = serializers.CharField(source='referred_by.full_name', read_only=True)
    referral_token = serializers.CharField(read_only=True)
    leader_level_name = serializers.SerializerMethodField()
    leader_level_color = serializers.SerializerMethodField()
    leader_level_order = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            'id', 'email', 'mobile', 'full_name', 'role',
            'referral_code', 'referral_token',
            'area', 'area_name', 'pin_code',
            'referred_by', 'referred_by_name',
            'is_active', 'inactive_reason', 'date_joined',
            'star_count', 'tickets_rated',
            'leader_level_name', 'leader_level_color', 'leader_level_order',
        )

    def get_leader_level_name(self, instance):
        if instance.role != 'leader':
            return None
        try:
            return instance.leader_profile.leader_level.name
        except Exception:
            return None

    def get_leader_level_color(self, instance):
        if instance.role != 'leader':
            return None
        try:
            return instance.leader_profile.leader_level.color
        except Exception:
            return None

    def get_leader_level_order(self, instance):
        if instance.role != 'leader':
            return None
        try:
            return instance.leader_profile.leader_level.level_order
        except Exception:
            return None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request and request.user.role != 'super_admin':
            data['referral_code'] = None
        return data


class AdminToggleActiveSerializer(serializers.Serializer):
    is_active = serializers.BooleanField(required=True)
    reason = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        if not data['is_active'] and not data.get('reason', '').strip():
            raise serializers.ValidationError({'reason': 'Reason is required when deactivating a user.'})
        return data