"""Owners who already run a business when the paywall arrives get 14 days to choose.

Without this, everyone using Velora today would be locked out of their bookings the
moment this is deployed. Each gets the cheapest plan that fits what they already run,
paid up for 14 days and not counted as a payment, so the first-month offer is still
theirs when they pay. Owners with no business yet choose a plan like a new sign-up.
"""

from datetime import timedelta

from django.db import migrations
from django.db.models import Count, Max
from django.utils import timezone

GRACE = timedelta(days=14)


def give_grace(apps, schema_editor):
    from billing.plans import smallest_plan_for

    Business = apps.get_model('business', 'Business')
    Subscription = apps.get_model('billing', 'Subscription')
    until = timezone.now() + GRACE
    owners = (Business.objects.values('business_owner')
              .annotate(businesses=Count('id', distinct=True)))
    for row in owners:
        most_staff = (Business.objects.filter(business_owner=row['business_owner'])
                      .annotate(staff=Count('business_staff')).aggregate(m=Max('staff'))['m'] or 0)
        plan = smallest_plan_for(row['businesses'], most_staff)
        Subscription.objects.get_or_create(
            owner_id=row['business_owner'], defaults={'plan': plan.code, 'paid_until': until})


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0001_initial'),
        ('business', '0008_business_creation_request_id'),
    ]

    operations = [migrations.RunPython(give_grace, migrations.RunPython.noop)]
