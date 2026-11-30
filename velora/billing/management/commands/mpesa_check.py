from django.core.management.base import BaseCommand, CommandError

from billing import mpesa
from billing.services import callback_url


class Command(BaseCommand):
    help = ('Check the M-Pesa settings without charging anyone: asks Safaricom for an access '
            'token and prints the callback address STK pushes will use.')

    def handle(self, *args, **options):
        from django.conf import settings

        if not mpesa.configured():
            raise CommandError('M-Pesa is not configured: set MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, '
                               'MPESA_CONSUMER_PASSKEY and MPESA_SHORT_CODE.')
        try:
            mpesa.access_token(force=True)
        except mpesa.MpesaError as exc:
            raise CommandError(f'Safaricom refused the credentials ({exc.code}): {exc}')
        self.stdout.write(self.style.SUCCESS('Safaricom accepted the consumer key and secret.'))
        self.stdout.write(f'Environment: {settings.MPESA_BASE_URL}')
        self.stdout.write(f'Transaction type: {settings.MPESA_TRANSACTION_TYPE}')
        if settings.MPESA_CALLBACK_BASE_URL:
            self.stdout.write('Callback address: ' + callback_url().rsplit('/hook/', 1)[0] + '/hook/<secret>/')
        else:
            self.stdout.write(self.style.WARNING(
                'MPESA_CALLBACK_BASE_URL is not set; the callback address is taken from each request.'))
