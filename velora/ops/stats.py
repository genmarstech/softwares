"""Platform-wide numbers for the admin console."""

from collections import Counter
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from business.types import BUSINESS_TYPES, OTHER


def _daily(qs, field, days, now):
    start = (now - timedelta(days=days - 1)).date()
    rows = (qs.filter(**{f'{field}__date__gte': start}).annotate(day=TruncDate(field, tzinfo=timezone.get_current_timezone()))
            .values('day').annotate(n=Count('id')))
    counts = {r['day']: r['n'] for r in rows}
    return [{'date': (start + timedelta(days=i)).isoformat(), 'value': counts.get(start + timedelta(days=i), 0)}
            for i in range(days)]


def platform_stats(days=30, now=None):
    from billing.models import MpesaPayment, Subscription
    from bookings.models import Booking
    from business.models import Business
    from notifications.models import Notification

    from .models import ErrorEvent, ErrorOccurrence, SupportTicket

    now = now or timezone.now()
    since = now - timedelta(days=days)
    User = get_user_model()
    owners = User.objects.filter(is_staff=False)

    states = Counter(s.state(now) for s in Subscription.objects.all())
    paid = MpesaPayment.objects.filter(status=MpesaPayment.Status.PAID)
    payments_period = MpesaPayment.objects.filter(created_at__gte=since)
    notes_period = Notification.objects.filter(created_at__gte=since)
    bookings_period = Booking.objects.filter(created_at__gte=since)

    by_channel = {}
    for row in notes_period.values('channel', 'status').annotate(n=Count('id')):
        entry = by_channel.setdefault(row['channel'], {'channel': row['channel'], 'sent': 0, 'failed': 0, 'other': 0})
        if row['status'] in ('sent', 'delivered'):
            entry['sent'] += row['n']
        elif row['status'] == 'failed':
            entry['failed'] += row['n']
        else:
            entry['other'] += row['n']

    return {
        'days': days,
        'totals': {
            'owners': owners.count(),
            'owners_new': owners.filter(date_joined__gte=since).count(),
            'businesses': Business.objects.count(),
            'businesses_new': Business.objects.filter(created_at__gte=since).count(),
            'businesses_suspended': Business.objects.exclude(suspended_at=None).count(),
            'bookings': Booking.objects.count(),
            'bookings_new': bookings_period.count(),
            'bookings_upcoming': Booking.objects.filter(start__gte=now, status__in=Booking.ACTIVE_STATUSES).count(),
            'revenue_kes': paid.aggregate(s=Sum('amount'))['s'] or 0,
            'revenue_kes_period': paid.filter(paid_at__gte=since).aggregate(s=Sum('amount'))['s'] or 0,
            'payments_ok_period': payments_period.filter(status='paid').count(),
            'payments_failed_period': payments_period.filter(status__in=['failed', 'cancelled', 'expired']).count(),
            'messages_period': notes_period.count(),
            'messages_failed_period': notes_period.filter(status='failed').count(),
            'errors_open': ErrorEvent.objects.filter(status='open', level='error').count(),
            'tickets_open': SupportTicket.objects.filter(status__in=SupportTicket.OPEN_STATUSES).count(),
        },
        'subscriptions': dict(states),
        'bookings_by_status': dict(bookings_period.values_list('status').annotate(n=Count('id')).values_list('status', 'n')),
        'bookings_by_channel': dict(bookings_period.values_list('channel').annotate(n=Count('id')).values_list('channel', 'n')),
        'businesses_by_category': [
            {'category': r['business_category'], 'n': r['n']}
            for r in Business.objects.values('business_category').annotate(n=Count('id')).order_by('-n')
        ],
        # What owners picked at "What do you do?", and what they typed under "Other",
        # so the team can see which trades to add next.
        'businesses_by_type': [
            {'type': r['business_type'] or '', 'label': BUSINESS_TYPES.get(r['business_type'], ('Not picked',))[0], 'n': r['n']}
            for r in Business.objects.values('business_type').annotate(n=Count('id')).order_by('-n')
        ],
        'other_types': [
            {'text': r['business_type_other'], 'n': r['n']}
            for r in Business.objects.filter(business_type=OTHER).exclude(business_type_other='')
            .values('business_type_other').annotate(n=Count('id')).order_by('-n')[:30]
        ],
        'messages_by_channel': sorted(by_channel.values(), key=lambda r: -(r['sent'] + r['failed'] + r['other'])),
        'series': {
            'signups': _daily(owners, 'date_joined', days, now),
            'businesses': _daily(Business.objects.all(), 'created_at', days, now),
            'bookings': _daily(Booking.objects.all(), 'created_at', days, now),
            'payments': _daily(paid, 'created_at', days, now),
            'errors': _daily(ErrorOccurrence.objects.all(),
                             'created_at', days, now),
        },
        'top_businesses': [
            {'id': b.id, 'name': b.business_name, 'slug': b.slug, 'bookings': b.n}
            for b in Business.objects.annotate(n=Count('bookings', filter=Q(bookings__created_at__gte=since)))
            .filter(n__gt=0).order_by('-n')[:8]
        ],
    }
