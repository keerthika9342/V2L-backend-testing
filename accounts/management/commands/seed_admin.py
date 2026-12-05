"""
seed_data.py already creates leaders/members/beneficiaries, but no one with
role='admin' or 'super_admin' — so there's no way to log into the admin
panel unless you separately run events' seed_demo_data (which creates one
as a side effect of seeding event demo data). This gives you a direct,
minimal way to get an admin account without pulling in unrelated demo data.

Place this file at: accounts/management/commands/seed_admin.py
(the accounts/management/ and accounts/management/commands/ folders and
 their __init__.py already exist in your project — just drop this file in
 alongside seed_data.py and setup_hierarchy.py)

Usage:
    python manage.py seed_admin
    Set SEED_ADMIN_EMAIL and SEED_ADMIN_PASSWORD in the environment first.

Run this AFTER seed_data (so an Area already exists to attach the admin to).

The command does not define a default admin password.
"""
from decouple import config
from django.core.management.base import BaseCommand, CommandError
from accounts.models import User
from geo.models import Area


class Command(BaseCommand):
    help = "Creates a super_admin user (seed_data.py doesn't create one)"

    def add_arguments(self, parser):
        parser.add_argument("--email", default=config("SEED_ADMIN_EMAIL", default=""))
        parser.add_argument("--full-name", default="Super Admin")
        parser.add_argument("--mobile", default="9000000000")
        parser.add_argument(
            "--area",
            default=None,
            help="Name of an existing Area to attach this admin to. "
                 "If omitted, the first Area found is used.",
        )

    def handle(self, *args, **options):
        email = options["email"]
        password = config("SEED_ADMIN_PASSWORD", default="")
        if not email or not password:
            raise CommandError(
                "Set SEED_ADMIN_EMAIL and SEED_ADMIN_PASSWORD before creating the admin account."
            )

        existing = User.objects.filter(email=email).first()
        if existing:
            if existing.role != "super_admin":
                raise CommandError("The configured admin email is already used by a non-admin account.")
            existing.set_password(password)
            existing.save(update_fields=["password"])
            self.stdout.write(self.style.WARNING(
                f"Existing super-admin password updated for '{email}'."
            ))
            return

        if options["area"]:
            try:
                area = Area.objects.get(name=options["area"])
            except Area.DoesNotExist:
                raise CommandError(
                    f"Area '{options['area']}' not found. Run `python manage.py "
                    f"seed_data` first, or check the name."
                )
        else:
            area = Area.objects.first()
            if not area:
                raise CommandError(
                    "No Area exists yet. Run `python manage.py seed_data` first."
                )

        user = User(
            email=email,
            mobile=options["mobile"],
            full_name=options["full_name"],
            role="super_admin",
            area=area,
            is_active=True,
            is_staff=True,
        )
        user.set_password(password)
        user.save()

        self.stdout.write(self.style.SUCCESS(
            f"Super admin created — email: {email}\n"
            "Store the configured password securely and change it after first login."
        ))
