from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from billing import services
from billing.models import EarlyAccessInvite


class Command(BaseCommand):
    help = ('Early access (every feature, nothing to pay). The same things can be done in the admin '
            'under Billing.\n\n'
            '  early_access link "Friends & family" --valid-days 14 --max-uses 20 --access-days 90\n'
            '  early_access grant someone@example.com [--days 90]\n'
            '  early_access remove someone@example.com\n'
            '  early_access list')

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='action', required=True)
        link = sub.add_parser('link', help='Make a sign-up link that gives early access.')
        link.add_argument('label', help='Who it is for, e.g. "Friends & family"')
        link.add_argument('--valid-days', type=int, help='The link stops working after this many days. Default: never.')
        link.add_argument('--max-uses', type=int, help='How many owners can join with it. Default: no limit.')
        link.add_argument('--access-days', type=int,
                          help='Days of early access each owner gets from joining. Default: no end date.')
        grant = sub.add_parser('grant', help="Give an existing owner early access.")
        grant.add_argument('email')
        grant.add_argument('--days', type=int, help='Default: no end date.')
        remove = sub.add_parser('remove', help="End an owner's early access now.")
        remove.add_argument('email')
        sub.add_parser('list', help='Show the links and who has early access.')

    def _owner(self, email):
        owner = get_user_model().objects.filter(email__iexact=email.strip()).first()
        if owner is None:
            raise CommandError(f'No account uses {email}.')
        return owner

    def handle(self, *args, **options):
        action = options['action']
        now = timezone.now()
        if action == 'link':
            invite = EarlyAccessInvite.objects.create(
                label=options['label'],
                expires_at=now + timedelta(days=options['valid_days']) if options['valid_days'] else None,
                max_uses=options['max_uses'], access_days=options['access_days'],
            )
            self.stdout.write(self.style.SUCCESS(invite.url))
        elif action == 'grant':
            owner = self._owner(options['email'])
            until = now + timedelta(days=options['days']) if options['days'] else None
            sub = services.grant_early_access(owner, until=until)
            end = f'until {sub.early_access_until:%d %b %Y}' if sub.early_access_until else 'with no end date'
            self.stdout.write(self.style.SUCCESS(f'{owner.email} has early access {end}.'))
        elif action == 'remove':
            owner = self._owner(options['email'])
            services.end_early_access(owner)
            self.stdout.write(self.style.SUCCESS(f'Early access ended for {owner.email}.'))
        else:
            for invite in EarlyAccessInvite.objects.all():
                state = invite.problem(now) or 'working'
                uses = f'{invite.uses}/{invite.max_uses}' if invite.max_uses is not None else invite.uses
                self.stdout.write(f'{invite.label}: {invite.url} [{state}, used {uses}]')
            from billing.models import Subscription
            for sub in Subscription.objects.filter(early_access=True).select_related('owner'):
                if sub.on_early_access(now):
                    end = f'until {sub.early_access_until:%d %b %Y}' if sub.early_access_until else 'no end date'
                    self.stdout.write(f'  {sub.owner.email}: {end}')
