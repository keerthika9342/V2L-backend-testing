"""
Two more services offered on the platform have no seed data at all yet:

  - SkillCategory: the list of hireable skills in the Skill Chat / work
    marketplace (Electrician, Plumber, Tutor, etc.) — without these, a
    member can't list a skill and a hirer has nothing to browse.
  - OrgCategory: the type an Organisation registers under (IT Company,
    NGO, School, etc.) — shown in the org registration form.

Fields verified directly against work_org/models.py in this upload.

Place this file at: work_org/management/commands/seed_work_org.py
(create empty __init__.py files in work_org/management/ and
 work_org/management/commands/ if they don't already exist)

Usage:
    python manage.py seed_work_org
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from work_org.models import SkillCategory, OrgCategory


SKILL_CATEGORIES = [
    "Electrician", "Plumber", "Carpenter", "Painter", "Mason",
    "AC Repair Technician", "Home Tutor", "Cook", "Driver",
    "Tailor", "Gardener", "Pest Control", "Mobile Repair Technician",
]

ORG_CATEGORIES = [
    "IT Company", "NGO", "School", "College", "Hospital / Clinic",
    "Retail Business", "Manufacturing", "Restaurant", "Construction Firm",
]


class Command(BaseCommand):
    help = "Seeds SkillCategory and OrgCategory reference data"

    @transaction.atomic
    def handle(self, *args, **options):
        skill_created = 0
        for name in SKILL_CATEGORIES:
            _, created = SkillCategory.objects.get_or_create(
                name=name, defaults={"is_active": True}
            )
            skill_created += int(created)

        org_created = 0
        for name in ORG_CATEGORIES:
            _, created = OrgCategory.objects.get_or_create(
                name=name, defaults={"is_active": True}
            )
            org_created += int(created)

        self.stdout.write(self.style.SUCCESS(
            f"Work/Org seed complete — skill categories created: {skill_created}, "
            f"org categories created: {org_created}"
        ))
