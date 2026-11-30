"""Email business owners about a major Velora release.

    python manage.py announce_release                      # dry run: who would get the current release
    python manage.py announce_release --test you@email.com # send one sample to yourself
    python manage.py announce_release --send               # send it to every owner who has not had it

Safe to run again: each owner gets each release once (ReleaseEmail), and owners who turned
update emails off are skipped. Only major releases (X.0.0) can be sent, unless --force.
"""

import time

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from releases import catalog, services


class Command(BaseCommand):
    help = 'Email business owners about a major Velora release (dry run unless --send).'

    def add_arguments(self, parser):
        parser.add_argument('--release', dest='version', default=catalog.VERSION,
                            help=f'Version to announce (default: current, {catalog.VERSION}).')
        parser.add_argument('--send', action='store_true', help='Actually send. Without it, only lists.')
        parser.add_argument('--test', metavar='EMAIL',
                            help='Send one sample to this address (uses the first owner\'s name). Records nothing.')
        parser.add_argument('--limit', type=int, default=0, help='Send to at most this many owners this run.')
        parser.add_argument('--pause', type=float, default=0.6,
                            help='Seconds between emails, to stay under the provider\'s rate limit.')
        parser.add_argument('--force', action='store_true', help='Allow a minor or patch release.')

    def handle(self, *args, **opts):
        release = catalog.get_release(opts['version'])
        if release is None:
            known = ', '.join(r.version for r in catalog.RELEASES)
            raise CommandError(f'No release {opts["version"]!r}. Known: {known}.')
        if not release.announce and not opts['force']:
            raise CommandError(f'{release.version} is a {release.kind} release. Only major releases are '
                               'emailed. Use --force if you really mean it.')

        self.stdout.write(f'Velora {release.version}: {release.title}')
        self.stdout.write(f'Subject: {services.email_subject(release)}')

        if opts['test']:
            owner = services.recipients(release).first() or get_user_model().objects.order_by('pk').first()
            if owner is None:
                raise CommandError('No accounts yet to fill in the sample.')
            services.send_announcement(release, owner, to=opts['test'], record=False)
            self.stdout.write(self.style.SUCCESS(f'Sample sent to {opts["test"]}.'))
            return

        people = list(services.recipients(release))
        if opts['limit']:
            people = people[:opts['limit']]
        self.stdout.write(f'{len(people)} owner(s) to email.')
        if not opts['send']:
            for owner in people[:20]:
                self.stdout.write(f'  {owner.email}')
            if len(people) > 20:
                self.stdout.write(f'  ... and {len(people) - 20} more')
            self.stdout.write('Dry run. Add --send to send.')
            return

        sent = failed = 0
        for i, owner in enumerate(people):
            try:
                services.send_announcement(release, owner)
                sent += 1
            except Exception as exc:  # keep going: one bad address must not stop the rest
                failed += 1
                self.stderr.write(f'  {owner.email}: {exc}')
            if opts['pause'] and i < len(people) - 1:
                time.sleep(opts['pause'])
        style = self.style.SUCCESS if not failed else self.style.WARNING
        self.stdout.write(style(f'Sent {sent}, failed {failed}. Run again to retry the failures.'))
