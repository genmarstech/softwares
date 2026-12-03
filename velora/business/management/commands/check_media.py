"""Are the uploaded logos still on disk, and what address do browsers get for them?

    docker compose exec api python manage.py check_media

Lists every business with a logo whose file is missing from MEDIA_ROOT (the
prod_media volume). Missing files usually mean the volume was removed
(`docker compose down -v`, `docker volume prune`) or the folder was wiped; restore
them from the newest backups/media_*.tar.gz (docs/DEPLOY.md).
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from business.media import absolute_media_url
from business.models import Business


class Command(BaseCommand):
    help = 'Report business logos whose files are missing, and the public logo address.'

    def handle(self, *args, **opts):
        with_logo = Business.objects.exclude(business_logo='').exclude(business_logo__isnull=True)
        missing = []
        for business in with_logo.order_by('id'):
            storage = business.business_logo.storage
            if not storage.exists(business.business_logo.name):
                missing.append(business)

        self.stdout.write(f'MEDIA_ROOT: {settings.MEDIA_ROOT}')
        self.stdout.write(f'VELORA_API_URL: {settings.VELORA_API_URL or "(not set: addresses follow each request)"}')
        self.stdout.write(f'{with_logo.count()} business(es) have a logo, {len(missing)} file(s) missing.')
        sample = with_logo.first()
        if sample:
            self.stdout.write(f'Example address: {absolute_media_url(None, sample.business_logo)}')
        for business in missing:
            self.stdout.write(self.style.WARNING(
                f'  missing: {business.slug} -> {business.business_logo.name}'
            ))
        if not missing:
            self.stdout.write(self.style.SUCCESS('Every logo file is on disk.'))
