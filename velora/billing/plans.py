"""Velora's paid tiers, from the pricing doc (Velora pricing tiers and onboarding requirements).

Basic's limits and all three prices are decided. Standard and Premium limits are the
doc's suggestions and can change here without a migration: a subscription stores the
plan's code, never its numbers, so changing a limit applies to everyone on that plan
from the next request.

The frontend keeps a copy of these numbers for the public Pricing page
(src/lib/plans.ts) but asks GET billing/plans/ first, so a change here shows up there
without a frontend deploy. The amount an owner is charged only ever comes from here.
"""

from dataclasses import asdict, dataclass

# One paid period. M-Pesa STK has no card-on-file renewals: the owner pays again each month.
PERIOD_DAYS = 30
# After a period ends the workspace keeps working this long, so a renewal that is a day
# late does not lock a salon out of its own bookings mid-morning.
GRACE_DAYS = 3
# An owner may skip paying during onboarding once. Their chosen plan then runs free
# for this long (its limits apply), with a reminder in the workspace to pay. When it
# runs out the workspace closes like an unpaid plan does.
TRIAL_DAYS = 7


@dataclass(frozen=True)
class Plan:
    code: str
    name: str
    price: int  # KES per month
    max_businesses: int
    max_staff_per_business: int
    # KES for the first month when the owner has never used the offer; None = no offer.
    first_month_price: int | None = None
    # Photos in a business's "Our work" catalog (shown on its booking page).
    max_work_photos_per_business: int = 30

    def as_dict(self):
        return asdict(self)


PLANS = {
    'basic': Plan('basic', 'Basic', 400, max_businesses=2, max_staff_per_business=5,
                  max_work_photos_per_business=30),
    'standard': Plan('standard', 'Standard', 750, max_businesses=5, max_staff_per_business=15, first_month_price=350,
                     max_work_photos_per_business=60),
    'premium': Plan('premium', 'Premium', 1000, max_businesses=10, max_staff_per_business=30, first_month_price=350,
                    max_work_photos_per_business=120),
}

# Owners on early access (given by the Velora team, nothing to pay) get this plan's limits.
EARLY_ACCESS_PLAN = 'premium'

PLAN_CHOICES = [(plan.code, plan.name) for plan in PLANS.values()]


def get_plan(code):
    return PLANS.get(code)


def smallest_plan_for(businesses, staff_per_business):
    """The cheapest plan that covers this much usage (Premium if nothing does)."""
    for plan in PLANS.values():
        if businesses <= plan.max_businesses and staff_per_business <= plan.max_staff_per_business:
            return plan
    return PLANS['premium']
