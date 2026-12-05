from django.db import models


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, unique=True, help_text="e.g. 01 for Cooperation")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f"{self.name} ({self.code})"


class Service(models.Model):
    # Which ticket flow this service is offered under.
    SCOPE_GENERAL = 'general'  # community/public problem — anyone can pick it up and solve it
    SCOPE_SELF = 'self'        # personal problem — the raiser selects one member to work with 1:1
    SCOPE_BOTH = 'both'

    SCOPE_CHOICES = [
        (SCOPE_GENERAL, 'General'),
        (SCOPE_SELF, 'Self'),
        (SCOPE_BOTH, 'Both'),
    ]

    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='services')
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=10)
    description = models.TextField(blank=True)
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, default=SCOPE_GENERAL)
    sla_days = models.PositiveIntegerField(
        help_text="Number of days to resolve this service after a member accepts"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('department', 'code')
        ordering = ['department', 'code']

    def __str__(self):
        return f"{self.name} ({self.department.code}-{self.code}) — {self.sla_days}d SLA"
