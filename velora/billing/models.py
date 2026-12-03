import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from .plans import EARLY_ACCESS_PLAN, GRACE_DAYS, PLAN_CHOICES, get_plan


def new_invite_code():
    # 10 url-safe characters: short enough to read out or type, too many to guess.
    return secrets.token_urlsafe(8)[:10]


class EarlyAccessInvite(models.Model):
    """A sign-up link that gives early access: every feature, nothing to pay.

    Made by the Velora team in the admin for friends, family and other early testers.
    The link works until ``expires_at`` (or forever if empty), for at most
    ``max_uses`` owners (or any number if empty), and stops at once when revoked.
    ``access_days`` is how long the early access lasts for each owner who joins
    with it, counted from the day they join; empty means it has no end date.
    """

    code = models.CharField(max_length=32, unique=True, default=new_invite_code)
    label = models.CharField(max_length=120, help_text='Who the link is for, e.g. "Friends & family, December"')
    expires_at = models.DateTimeField(
        null=True, blank=True, help_text='The link stops working after this. Empty = never.')
    max_uses = models.PositiveIntegerField(
        null=True, blank=True, help_text='How many owners can join with it. Empty = no limit.')
    uses = models.PositiveIntegerField(default=0, editable=False)
    access_days = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='How many days of early access each owner gets from the day they join. Empty = no end date.')
    revoked = models.BooleanField(default=False, help_text='Tick to switch the link off now.')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'early access link'

    @property
    def url(self):
        return f'{settings.FRONTEND_URL}/early-access/{self.code}'

    def problem(self, now=None):
        """Why the link can't be used now ('revoked', 'expired', 'used_up'), or ''."""
        now = now or timezone.now()
        if self.revoked:
            return 'revoked'
        if self.expires_at and now >= self.expires_at:
            return 'expired'
        if self.max_uses is not None and self.uses >= self.max_uses:
            return 'used_up'
        return ''

    def is_usable(self, now=None):
        return not self.problem(now)

    def __str__(self):
        return f'{self.label} ({self.code})'


class Subscription(models.Model):
    """The tier a business owner pays for, and how long they have paid for.

    One per owner: the plan covers every business the owner runs. ``paid_until`` is
    empty until the first payment goes through, so "chose a plan but never paid" and
    "paid and lapsed" are told apart.
    """

    class State:
        UNPAID = 'unpaid'
        TRIAL = 'trial'
        ACTIVE = 'active'
        GRACE = 'grace'
        EXPIRED = 'expired'
        EARLY_ACCESS = 'early_access'

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='subscription')
    plan = models.CharField(max_length=20, choices=PLAN_CHOICES)
    paid_until = models.DateTimeField(null=True, blank=True)
    # Set when the owner chose "Skip for now" at onboarding. Never cleared, so the
    # free days are had once.
    trial_until = models.DateTimeField(null=True, blank=True)
    first_month_offer_used = models.BooleanField(default=False)
    # Early access: the Velora team lets this owner use every feature without paying
    # (friends, family, early testers). Given in the admin or through an
    # EarlyAccessInvite link. While it lasts it outranks the paid plan; when it ends
    # the owner is back to whatever they had paid for, or the plan page.
    early_access = models.BooleanField(
        default=False, help_text='Every feature, nothing to pay, shown as "Early access" in the workspace.')
    early_access_until = models.DateTimeField(
        null=True, blank=True, help_text='When early access ends. Empty = no end date.')
    early_access_invite = models.ForeignKey(
        EarlyAccessInvite, on_delete=models.SET_NULL, null=True, blank=True, related_name='subscriptions',
        help_text='The link they joined with, if any.')
    early_access_since = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def on_early_access(self, now=None):
        if not self.early_access:
            return False
        return self.early_access_until is None or (now or timezone.now()) < self.early_access_until

    @property
    def plan_info(self):
        # Early access unlocks everything, so its limits are the biggest plan's.
        if self.on_early_access():
            return get_plan(EARLY_ACCESS_PLAN)
        return get_plan(self.plan)

    def state(self, now=None):
        now = now or timezone.now()
        if self.on_early_access(now):
            return self.State.EARLY_ACCESS
        if self.paid_until and now < self.paid_until:
            return self.State.ACTIVE
        if self.trial_until and now < self.trial_until:
            return self.State.TRIAL
        if self.paid_until is None:
            return self.State.EXPIRED if self.trial_until else self.State.UNPAID
        if now < self.paid_until + timedelta(days=GRACE_DAYS):
            return self.State.GRACE
        return self.State.EXPIRED

    def has_access(self, now=None):
        return self.state(now) in (self.State.EARLY_ACCESS, self.State.ACTIVE, self.State.TRIAL, self.State.GRACE)

    def __str__(self):
        return f'{self.owner} on {self.plan}'


class MpesaPayment(models.Model):
    """One M-Pesa STK push for a plan, from the moment we decide to send it.

    The row is written before Safaricom is called, so a push whose answer never came
    back (a timeout) is still on record and its callback can still be matched to it.
    Kept when the owner is deleted: it is a record of money received.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Waiting for the customer'
        PAID = 'paid', 'Paid'
        FAILED = 'failed', 'Failed'
        CANCELLED = 'cancelled', 'Cancelled on the phone'
        EXPIRED = 'expired', 'No answer from M-Pesa'

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='mpesa_payments')
    # Sent by the browser with each "Pay" press. A retry after a dropped connection
    # carries the same id and gets the first attempt back instead of a second prompt.
    request_id = models.UUIDField()
    plan = models.CharField(max_length=20, choices=PLAN_CHOICES)
    amount = models.PositiveIntegerField(help_text='KES')
    is_first_month_offer = models.BooleanField(default=False)
    phone = models.CharField(max_length=15, help_text='The number the prompt went to, 2547XXXXXXXX')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    merchant_request_id = models.CharField(max_length=64, blank=True, default='')
    checkout_request_id = models.CharField(max_length=64, null=True, blank=True, unique=True)
    result_code = models.IntegerField(null=True, blank=True)
    result_desc = models.CharField(max_length=255, blank=True, default='')
    receipt_number = models.CharField(max_length=20, null=True, blank=True, unique=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    # Set once the payment has extended the subscription, so a repeated callback or a
    # status check racing the callback can never add the month twice.
    applied = models.BooleanField(default=False)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['owner', 'request_id'], name='unique_mpesa_payment_request'),
        ]
        indexes = [models.Index(fields=['status', 'created_at'])]

    def __str__(self):
        return f'KES {self.amount} {self.plan} for {self.owner} ({self.status})'


class FirstMonthOffer(models.Model):
    """Who has had the KES 350 first month, kept apart from the account that had it.

    The offer is once per owner and must not come back by opening a second account, so
    it is remembered by the M-Pesa number that paid and the email as well as the
    account, and the row outlives the account.
    """

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    phone = models.CharField(max_length=15, db_index=True)
    email = models.EmailField(db_index=True)
    payment = models.OneToOneField(MpesaPayment, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'First-month offer used by {self.email} / {self.phone}'


class MpesaCallback(models.Model):
    """Every STK callback exactly as Safaricom sent it.

    Holds no credentials (Safaricom sends none), only the result and, on success, the
    receipt, amount and phone. Kept so a callback that matched no payment can still be
    found and reconciled by hand from the admin.
    """

    checkout_request_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    result_code = models.IntegerField(null=True, blank=True)
    payload = models.JSONField()
    payment = models.ForeignKey(MpesaPayment, on_delete=models.SET_NULL, null=True, blank=True, related_name='callbacks')
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-received_at']

    def __str__(self):
        return f'Callback {self.checkout_request_id or "?"} ({self.result_code})'
