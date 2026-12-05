from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Email is required')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', User.SUPER_ADMIN)
        extra_fields.setdefault('is_active', True)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    SUPER_ADMIN = 'super_admin'
    ADMIN = 'admin'
    LEADER = 'leader'
    MEMBER = 'member'
    BENEFICIARY = 'beneficiary'

    ROLE_CHOICES = [
        (SUPER_ADMIN, 'Super Admin'),
        (ADMIN, 'Admin'),
        (LEADER, 'Leader'),
        (MEMBER, 'Member'),
        (BENEFICIARY, 'Beneficiary'),
    ]

    GENDER_CHOICES = [
        ('M', 'Male'),
        ('F', 'Female'),
        ('O', 'Other'),
    ]

    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'), ('A-', 'A-'),
        ('B+', 'B+'), ('B-', 'B-'),
        ('AB+', 'AB+'), ('AB-', 'AB-'),
        ('O+', 'O+'), ('O-', 'O-'),
    ]

    # Auth fields
    email = models.EmailField(unique=True)
    mobile = models.CharField(max_length=15, unique=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=BENEFICIARY)

    # Personal info
    full_name = models.CharField(max_length=150)
    age = models.PositiveIntegerField(null=True, blank=True)
    dob = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, null=True, blank=True)
    blood_group = models.CharField(max_length=3, choices=BLOOD_GROUP_CHOICES, null=True, blank=True)
    profile_photo = models.ImageField(upload_to='profiles/', null=True, blank=True)
    id_proof = models.FileField(upload_to='id_proofs/', null=True, blank=True)

    # Address
    street = models.CharField(max_length=255, blank=True)
    address = models.TextField(blank=True)
    primary_contact = models.CharField(max_length=15, blank=True)

    # Geo (FK set after geo app models exist — set via signal/save)
    area = models.ForeignKey(
        'geo.Area', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='users'
    )

    # Referral
    referral_code = models.CharField(max_length=60, unique=True, null=True, blank=True)
    # Token used in public referral links — hides the meaningful referral_code pattern
    referral_token = models.CharField(max_length=32, unique=True, null=True, blank=True)
    referred_by = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='referrals_made'
    )

    # Status
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    inactive_reason = models.TextField(blank=True)
    date_joined = models.DateTimeField(default=timezone.now)

    # Star rating (cumulative sum)
    star_count = models.IntegerField(default=0)
    tickets_rated = models.PositiveIntegerField(default=0)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name', 'mobile']

    class Meta:
        verbose_name = 'User'
        verbose_name_plural = 'Users'
        ordering = ['-date_joined']

    def __str__(self):
        return f"{self.full_name} ({self.role}) — {self.referral_code}"

    @property
    def is_leader(self):
        return self.role == self.LEADER

    @property
    def is_member(self):
        return self.role == self.MEMBER

    @property
    def is_beneficiary(self):
        return self.role == self.BENEFICIARY

    @property
    def is_admin(self):
        return self.role in (self.ADMIN, self.SUPER_ADMIN)

    def add_star_rating(self, value):
        """Add a -5 to +5 rating to cumulative count."""
        self.star_count += value
        self.tickets_rated += 1
        self.save(update_fields=['star_count', 'tickets_rated'])