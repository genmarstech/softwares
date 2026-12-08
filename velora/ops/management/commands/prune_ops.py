from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from ops.models import ActivityLog, ErrorEvent


class Command(BaseCommand):
    help = 'Delete activity log entries and resolved/ignored errors older than --days (default 365).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=365)

    def handle(self, *args, days, **options):
        cutoff = timezone.now() - timedelta(days=days)
        a, _ = ActivityLog.objects.filter(created_at__lt=cutoff).delete()
        e, _ = ErrorEvent.objects.filter(last_seen__lt=cutoff).exclude(status='open').delete()
        self.stdout.write(f'Deleted {a} activity entries and {e} old errors (older than {days} days).')
