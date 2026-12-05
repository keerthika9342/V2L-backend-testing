from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Seed default leader levels and migrate existing leaders to Level 1'

    def handle(self, *args, **options):
        from hierarchy.models import LeaderLevel, LeaderLevelPermission, LeaderProfile
        from accounts.models import User

        with transaction.atomic():
            # Create default levels if none exist
            if not LeaderLevel.objects.exists():
                levels_data = [
                    {'name': 'Street Leader',   'short_name': 'Street',   'level_order': 1, 'member_threshold': 7,  'color': '#6366f1'},
                    {'name': 'Village Leader',  'short_name': 'Village',  'level_order': 2, 'member_threshold': 5,  'color': '#8b5cf6'},
                    {'name': 'Taluk Leader',    'short_name': 'Taluk',    'level_order': 3, 'member_threshold': 5,  'color': '#f59e0b'},
                    {'name': 'Zone Leader',     'short_name': 'Zone',     'level_order': 4, 'member_threshold': 4,  'color': '#f97316'},
                    {'name': 'District Leader', 'short_name': 'District', 'level_order': 5, 'member_threshold': 3,  'color': '#ef4444'},
                    {'name': 'State Leader',    'short_name': 'State',    'level_order': 6, 'member_threshold': 3,  'color': '#dc2626'},
                    {'name': 'Country Leader',  'short_name': 'Country',  'level_order': 7, 'member_threshold': 2,  'color': '#16a34a'},
                ]
                created_levels = []
                for ld in levels_data:
                    level = LeaderLevel.objects.create(**ld)
                    created_levels.append(level)
                    self.stdout.write(f'  Created: {level.name}')

                # Set parent relationships
                for i, level in enumerate(created_levels):
                    if i + 1 < len(created_levels):
                        level.parent_level = created_levels[i + 1]
                        level.save(update_fields=['parent_level'])

                # Seed default permissions for each level
                modules = ['tickets', 'members', 'referrals', 'services', 'notifications', 'profile', 'promotions', 'reports']
                for level in created_levels:
                    for module in modules:
                        LeaderLevelPermission.objects.get_or_create(
                            leader_level=level,
                            module=module,
                            defaults={
                                'can_view': True,
                                'can_create': module in ['tickets'],
                                'can_edit': False,
                                'can_delete': False,
                                'can_reject': module == 'tickets',
                                'can_approve': module == 'promotions',
                            }
                        )
                self.stdout.write(self.style.SUCCESS('Default levels created.'))
            else:
                self.stdout.write('Leader levels already exist — skipping seed.')

            # Migrate existing leaders to Level 1
            level_1 = LeaderLevel.objects.order_by('level_order').first()
            if level_1:
                existing_leaders = User.objects.filter(role='leader')
                migrated = 0
                for leader in existing_leaders:
                    profile, created = LeaderProfile.objects.get_or_create(
                        user=leader,
                        defaults={
                            'leader_level': level_1,
                            'personal_stars': leader.star_count,
                            'personal_tickets_rated': leader.tickets_rated,
                        }
                    )
                    if created:
                        migrated += 1
                        self.stdout.write(f'  Migrated: {leader.full_name} → {level_1.name}')

                self.stdout.write(self.style.SUCCESS(
                    f'Migrated {migrated} existing leaders to {level_1.name}.'
                ))

        self.stdout.write(self.style.SUCCESS('Hierarchy setup complete.'))