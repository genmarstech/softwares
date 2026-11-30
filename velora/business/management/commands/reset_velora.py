"""Empty Velora's database, so the next person in signs up to a clean product.

    python manage.py reset_velora          # dry run: what would go, nothing is deleted
    python manage.py reset_velora --yes    # delete it

In production, back up first. docs/DEPLOY.md, "Starting again from empty", has the commands.

What goes: every row of every table. Accounts, businesses, staff, services, customers,
bookings, M-Pesa payments and subscriptions, first-month offers, notifications, bot chats,
sessions, release-note state. Uploaded logos go too, unless --keep-media.

What stays: the schema and the migration history, plus Django's content types and
permissions, which are rebuilt from the code and which the admin needs. Nothing else is
seed data: plans live in billing/plans.py and release notes in releases/catalog.py, so a
wiped database has every plan and every release it had before.

Deleting the first-month offer rows is the point, not a side effect: an M-Pesa number that
used the KES 350 offer gets it again, because the people who used it no longer exist.
"""

import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.color import no_style
from django.db import connection, transaction

# Not data: these describe the code, and wiping them breaks the admin until the next migrate.
KEEP_TABLES = {'django_migrations', 'django_content_type', 'auth_permission'}


class Command(BaseCommand):
    help = 'Delete every account, business, booking and payment. Dry run unless --yes.'

    def add_arguments(self, parser):
        parser.add_argument('--yes', action='store_true', help='Actually delete. Without it, only reports.')
        parser.add_argument('--keep-media', action='store_true', help='Leave uploaded logos on disk.')

    def handle(self, *args, **opts):
        tables = sorted(
            t for t in connection.introspection.django_table_names(only_existing=True, include_views=False)
            if t not in KEEP_TABLES
        )
        db = settings.DATABASES['default']
        self.stdout.write(f'Database: {db["NAME"]} on {db.get("HOST") or "local file"}')

        counts = {}
        with connection.cursor() as cursor:
            for table in tables:
                cursor.execute(f'SELECT COUNT(*) FROM {connection.ops.quote_name(table)}')
                counts[table] = cursor.fetchone()[0]
        for table in tables:
            if counts[table]:
                self.stdout.write(f'  {table}: {counts[table]}')
        total = sum(counts.values())
        media = Path(settings.MEDIA_ROOT)
        media_items = list(media.iterdir()) if media.is_dir() and not opts['keep_media'] else []
        self.stdout.write(f'{total} row(s) in {len(tables)} table(s); {len(media_items)} item(s) in {media}.')

        if not opts['yes']:
            self.stdout.write(self.style.WARNING('Dry run: nothing deleted. Add --yes to delete all of it.'))
            return

        sql = connection.ops.sql_flush(no_style(), tables, reset_sequences=True, allow_cascade=True)
        with transaction.atomic():
            connection.ops.execute_sql_flush(sql)

        # After the rows, so a failed flush never leaves businesses pointing at missing logos.
        for item in media_items:
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()

        self.stdout.write(self.style.SUCCESS(
            f'Deleted {total} row(s) and {len(media_items)} media item(s). Velora is empty: '
            'the next sign-up starts from scratch.'
        ))
