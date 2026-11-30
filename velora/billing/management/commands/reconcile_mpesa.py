from django.core.management.base import BaseCommand

from billing.services import reconcile_pending


class Command(BaseCommand):
    help = 'Ask Safaricom about M-Pesa payments still waiting for a callback, and settle them.'

    def handle(self, *args, **options):
        changed = reconcile_pending()
        if changed:
            self.stdout.write(f'Settled {changed} M-Pesa payment(s).')
