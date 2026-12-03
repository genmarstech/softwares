"""Plans, the first-month offer, plan limits and the life of an M-Pesa payment.

How a payment moves:

    checkout()  writes a PENDING row, then sends the STK push
        |
        +-- callback (Safaricom -> /billing/stk/hook/<secret>/)   } whichever comes
        +-- refresh_payment() asks Safaricom (STK query)           } first decides it
        |
    PAID (subscription extended once) / CANCELLED / FAILED / EXPIRED

The callback is the normal path. The query is the safety net for callbacks that never
arrive (the tunnel was down, Cloudflare challenged Safaricom), and runs from the
status the browser polls and from the scheduler every minute. A success that arrives
after we gave up (EXPIRED, FAILED) still counts: the money has left the customer's
account, so the month is theirs.
"""

import hmac
import logging
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from customers.phones import normalize_phone

from . import mpesa
from .models import EarlyAccessInvite, FirstMonthOffer, MpesaCallback, MpesaPayment, Subscription
from .plans import EARLY_ACCESS_PLAN, PERIOD_DAYS, PLANS, TRIAL_DAYS, get_plan

logger = logging.getLogger('velora.billing')

# Safaricom keeps a prompt on the phone for about a minute. After this long with no
# callback and no answer from a status check, the browser is told we gave up waiting.
PAYMENT_EXPIRES_AFTER = timedelta(minutes=3)
# A status check is pointless before the customer could have answered, and Daraja
# rate-limits it, so a payment is checked at most this often.
FIRST_CHECK_AFTER = timedelta(seconds=20)
CHECK_EVERY = timedelta(seconds=10)
# A push whose answer timed out has no CheckoutRequestID; its callback is matched by
# phone and amount within this window.
UNSURE_MATCH_WINDOW = timedelta(minutes=15)

CANCELLED_CODES = {1032}
FRIENDLY_RESULTS = {
    1: 'Your M-Pesa balance was not enough for this payment.',
    1032: 'The payment was cancelled on the phone.',
    1037: "We couldn't reach your phone. Check it is on and has signal, then try again.",
    2001: 'The M-Pesa PIN was wrong. Try again.',
    1001: 'Another M-Pesa payment is in progress on this number. Wait a minute and try again.',
    1019: 'The payment request expired before it was approved. Try again.',
}


class BillingError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = 'billing_error'

    def __init__(self, detail, code=None, status_code=None, **extra):
        super().__init__(detail, code)
        if status_code:
            self.status_code = status_code
        self.code = code or self.default_code
        self.extra = extra


class SubscriptionRequired(APIException):
    status_code = status.HTTP_402_PAYMENT_REQUIRED
    default_code = 'subscription_required'
    default_detail = 'Choose a plan to open your workspace.'


class PlanLimitReached(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = 'plan_limit'


def paywall_enabled():
    return settings.VELORA_PAYWALL_ENABLED


# ---------------------------------------------------------------------------
# Subscriptions and limits
# ---------------------------------------------------------------------------

def subscription_for(owner):
    return Subscription.objects.filter(owner=owner).first()


def has_workspace_access(owner):
    if not paywall_enabled():
        return True
    sub = subscription_for(owner)
    return bool(sub and sub.has_access())


def _limit_message(plan, what):
    bigger = next((p for p in PLANS.values() if p.price > plan.price), None)
    upgrade = f' Upgrade to {bigger.name} to add more.' if bigger else ''
    return f'Your {plan.name} plan includes {what}.{upgrade}'


def _locked_plan(owner):
    """The owner's plan, with their subscription row locked until the transaction ends.

    Two "add business" requests racing each other then queue up behind the lock and
    the second one sees the first one's business when it counts.
    """
    sub = Subscription.objects.select_for_update().filter(owner=owner).first()
    if sub is None or not sub.has_access():
        raise SubscriptionRequired()
    return sub.plan_info


def check_can_add_business(owner):
    """Call inside the transaction that creates the business."""
    if not paywall_enabled():
        return
    from business.models import Business

    plan = _locked_plan(owner)
    if Business.objects.filter(business_owner=owner).count() >= plan.max_businesses:
        noun = 'business' if plan.max_businesses == 1 else 'businesses'
        raise PlanLimitReached({
            'detail': _limit_message(plan, f'{plan.max_businesses} {noun}'),
            'code': 'plan_limit', 'limit': 'businesses', 'plan': plan.code,
        })


def check_can_add_staff(business):
    """Call inside the transaction that adds the staff member."""
    if not paywall_enabled():
        return
    from business.models import BusinessStaff

    plan = _locked_plan(business.business_owner)
    if BusinessStaff.objects.filter(business=business).count() >= plan.max_staff_per_business:
        raise PlanLimitReached({
            'detail': _limit_message(plan, f'{plan.max_staff_per_business} team members per business'),
            'code': 'plan_limit', 'limit': 'staff', 'plan': plan.code,
        })


def check_can_add_work_photo(business):
    """Call inside the transaction that adds a photo to the business's work catalog."""
    if not paywall_enabled():
        return
    from business.models import WorkPhoto

    plan = _locked_plan(business.business_owner)
    limit = plan.max_work_photos_per_business
    if WorkPhoto.objects.filter(business=business).count() >= limit:
        raise PlanLimitReached({
            'detail': _limit_message(plan, f'{limit} work photos per business'),
            'code': 'plan_limit', 'limit': 'work_photos', 'plan': plan.code,
        })


def work_photo_limit(business):
    """How many work photos this business may show (its owner's plan; the biggest without a paywall)."""
    if not paywall_enabled():
        return max(p.max_work_photos_per_business for p in PLANS.values())
    sub = subscription_for(business.business_owner)
    plan = sub.plan_info if sub else None
    return plan.max_work_photos_per_business if plan else PLANS['basic'].max_work_photos_per_business


# ---------------------------------------------------------------------------
# The first-month offer
# ---------------------------------------------------------------------------

def mpesa_phone(value):
    """``0712 345 678`` -> ``254712345678``, or '' if it is not a Kenyan mobile number."""
    normalized = normalize_phone(value)
    digits = normalized.lstrip('+')
    if len(digits) == 12 and digits.startswith('254') and digits[3] in '17':
        return digits
    return ''


def offer_used(owner, phone=''):
    """Has this owner, or anyone paying from this number, had the first-month offer?"""
    sub = subscription_for(owner)
    if sub and sub.first_month_offer_used:
        return True
    phones = {p for p in (mpesa_phone(phone), mpesa_phone(owner.phone_number)) if p}
    used = Q(owner=owner) | Q(email__iexact=owner.email)
    if phones:
        used |= Q(phone__in=phones)
    return FirstMonthOffer.objects.filter(used).exists()


def has_paid_before(owner):
    return MpesaPayment.objects.filter(owner=owner, status=MpesaPayment.Status.PAID).exists()


def quote(owner, plan, phone=''):
    """(amount in KES, whether it is the first-month offer) for ``owner`` paying for ``plan``."""
    if plan.first_month_price is not None and not has_paid_before(owner) and not offer_used(owner, phone):
        return plan.first_month_price, True
    return plan.price, False


# ---------------------------------------------------------------------------
# What the frontend is told
# ---------------------------------------------------------------------------

def payment_payload(payment):
    message = ''
    if payment.status in (MpesaPayment.Status.FAILED, MpesaPayment.Status.CANCELLED):
        message = FRIENDLY_RESULTS.get(payment.result_code) or payment.result_desc or 'The payment did not go through.'
    elif payment.status == MpesaPayment.Status.EXPIRED:
        message = ("We didn't hear back from M-Pesa. If money left your account, your plan will "
                   'switch on by itself within a few minutes. Otherwise, try again.')
    return {
        'id': payment.id,
        'plan': payment.plan,
        'amount': payment.amount,
        'is_first_month_offer': payment.is_first_month_offer,
        'phone': payment.phone,
        'status': payment.status,
        'message': message,
        'receipt_number': payment.receipt_number or '',
        'created_at': payment.created_at,
        'paid_at': payment.paid_at,
    }


def billing_summary(owner):
    from business.models import Business

    sub = subscription_for(owner)
    plan = sub.plan_info if sub else None
    state = sub.state() if sub else 'none'
    return {
        'paywall': paywall_enabled(),
        'state': state,
        'has_access': has_workspace_access(owner),
        'plan': plan.as_dict() if plan else None,
        'paid_until': sub.paid_until if sub else None,
        'trial_until': sub.trial_until if sub else None,
        'trial_available': trial_available(owner, sub),
        'trial_days': TRIAL_DAYS,
        'offer_available': not has_paid_before(owner) and not offer_used(owner),
        # Owners who had a business before the paywall were given free days on a plan
        # picked for them (migration 0002). They have not chosen a tier or paid, and
        # the workspace keeps telling them so until they do.
        'complimentary': bool(sub and sub.paid_until and not sub.trial_until and not has_paid_before(owner)),
        'businesses': Business.objects.filter(business_owner=owner).count(),
        'phone': mpesa_phone(owner.phone_number),
        # Given by the Velora team: every feature, nothing to pay. ``state`` is then
        # 'early_access'; the end date is empty when it has none.
        'early_access': bool(sub and sub.on_early_access()),
        'early_access_until': sub.early_access_until if sub and sub.on_early_access() else None,
    }


# ---------------------------------------------------------------------------
# Early access (friends, family, early testers: every feature, nothing to pay)
# ---------------------------------------------------------------------------

INVITE_PROBLEMS = {
    'not_found': "This early access link doesn't exist. Check you copied all of it.",
    'revoked': 'This early access link has been switched off.',
    'expired': 'This early access link has expired.',
    'used_up': 'This early access link has already been used by as many people as it allows.',
}


class InviteError(BillingError):
    pass


def grant_early_access(owner, *, until=None, invite=None, now=None):
    """Give ``owner`` early access until ``until`` (None = no end date).

    If they already have early access, the later end wins, so a second link or a
    grant from the admin never shortens it.
    """
    now = now or timezone.now()
    with transaction.atomic():
        sub, _ = Subscription.objects.select_for_update().get_or_create(
            owner=owner, defaults={'plan': EARLY_ACCESS_PLAN})
        if sub.on_early_access(now):
            if sub.early_access_until is None or until is None:
                until = None
            else:
                until = max(until, sub.early_access_until)
        else:
            sub.early_access_since = now
        sub.early_access = True
        sub.early_access_until = until
        if invite is not None:
            sub.early_access_invite = invite
        sub.save()
    return sub


def end_early_access(owner):
    Subscription.objects.filter(owner=owner).update(early_access=False, updated_at=timezone.now())


def invite_info(code):
    """What the public early access page shows about a link (never who it is for)."""
    invite = EarlyAccessInvite.objects.filter(code=str(code or '').strip()).first()
    problem = invite.problem() if invite else 'not_found'
    return {
        'valid': not problem,
        'code': problem or 'ok',
        'detail': INVITE_PROBLEMS.get(problem, ''),
        'expires_at': invite.expires_at if invite and not problem else None,
        'access_days': invite.access_days if invite and not problem else None,
    }


def claim_invite(owner, code, now=None):
    """Use an early access link for ``owner``. Counts once per owner per link."""
    now = now or timezone.now()
    code = str(code or '').strip()
    with transaction.atomic():
        invite = EarlyAccessInvite.objects.select_for_update().filter(code=code).first() if code else None
        sub = subscription_for(owner)
        if invite and sub and sub.early_access_invite_id == invite.pk and sub.on_early_access(now):
            return sub  # Already joined with this link (a retry or a second tab).
        problem = invite.problem(now) if invite else 'not_found'
        if problem:
            raise InviteError(INVITE_PROBLEMS[problem], problem,
                              status_code=404 if problem == 'not_found' else 410)
        until = now + timedelta(days=invite.access_days) if invite.access_days else None
        sub = grant_early_access(owner, until=until, invite=invite, now=now)
        EarlyAccessInvite.objects.filter(pk=invite.pk).update(uses=F('uses') + 1)
    logger.info('Owner %s joined early access with link %s', owner.pk, invite.pk)
    return sub


# ---------------------------------------------------------------------------
# Skipping payment at onboarding
# ---------------------------------------------------------------------------

def trial_available(owner, sub=None):
    sub = sub if sub is not None else subscription_for(owner)
    if sub and (sub.trial_until or sub.paid_until):
        return False
    return not has_paid_before(owner)


def start_trial(owner, plan_code):
    """"Skip for now": the chosen plan, free for TRIAL_DAYS, once per owner."""
    plan = get_plan(plan_code)
    if plan is None:
        raise BillingError('Choose Basic, Standard or Premium.', 'invalid_plan')
    with transaction.atomic():
        sub, _ = Subscription.objects.select_for_update().get_or_create(owner=owner, defaults={'plan': plan.code})
        if not trial_available(owner, sub):
            raise BillingError('Your free days have already been used. Pay to open your workspace.',
                               'trial_used', status_code=409)
        sub.plan = plan.code
        sub.trial_until = timezone.now() + timedelta(days=TRIAL_DAYS)
        sub.save(update_fields=['plan', 'trial_until', 'updated_at'])
    return sub


# ---------------------------------------------------------------------------
# Paying
# ---------------------------------------------------------------------------

def callback_secret():
    """The secret path segment Safaricom calls back on.

    Daraja does not sign its callbacks, so an unguessable URL is what stops anyone
    else from posting a fake "paid". Derived from SECRET_KEY unless set explicitly.
    """
    if settings.MPESA_CALLBACK_SECRET:
        return settings.MPESA_CALLBACK_SECRET
    return hmac.new(settings.SECRET_KEY.encode(), b'velora-mpesa-stk-callback', sha256).hexdigest()[:40]


def callback_url(request=None):
    path = reverse('mpesa_stk_callback', args=[callback_secret()])
    base = settings.MPESA_CALLBACK_BASE_URL
    if not base and request is not None:
        base = request.build_absolute_uri('/')
    return f'{base.rstrip("/")}{path}'


def checkout(owner, *, plan_code, phone, request_id, expected_amount=None, request=None):
    """Start paying for ``plan_code`` with an STK push to ``phone``. Returns the payment.

    Safe to call again with the same ``request_id``: the first attempt comes back.
    """
    plan = get_plan(plan_code)
    if plan is None:
        raise BillingError('Choose Basic, Standard or Premium.', 'invalid_plan')
    msisdn = mpesa_phone(phone)
    if not msisdn:
        raise BillingError('Enter a Safaricom number, like 0712 345 678.', 'invalid_phone')
    if not mpesa.configured():
        raise BillingError('M-Pesa payments are not available right now. Please try again later.',
                           'not_configured', status_code=503)

    existing = MpesaPayment.objects.filter(owner=owner, request_id=request_id).first()
    if existing:
        return existing

    with transaction.atomic():
        sub, _ = Subscription.objects.select_for_update().get_or_create(owner=owner, defaults={'plan': plan.code})
        if sub.paid_until is None and sub.plan != plan.code:
            # Never paid yet: the plan they are paying for is the one they chose.
            sub.plan = plan.code
            sub.save(update_fields=['plan', 'updated_at'])
        waiting = MpesaPayment.objects.filter(
            owner=owner, status=MpesaPayment.Status.PENDING,
            created_at__gte=timezone.now() - PAYMENT_EXPIRES_AFTER,
        ).first()
        if waiting:
            raise BillingError(
                'An M-Pesa prompt is already on its way to your phone. Finish or cancel it first.',
                'payment_in_progress', status_code=409, payment=payment_payload(waiting))
        amount, is_offer = quote(owner, plan, msisdn)
        if expected_amount is not None and int(expected_amount) != amount:
            raise BillingError(
                f'The price for this number is KES {amount:,}. The first-month offer has already been used.'
                if not is_offer else f'The price is KES {amount:,}.',
                'price_changed', status_code=409, amount=amount, is_first_month_offer=is_offer)
        try:
            payment = MpesaPayment.objects.create(
                owner=owner, request_id=request_id, plan=plan.code, amount=amount,
                is_first_month_offer=is_offer, phone=msisdn,
            )
        except IntegrityError:
            # The same request arrived twice at once; the other one wrote it.
            return MpesaPayment.objects.get(owner=owner, request_id=request_id)

    try:
        ids = mpesa.stk_push(
            phone=msisdn, amount=amount, callback_url=callback_url(request),
            reference='Velora', description=f'Velora {plan.name}',
        )
    except mpesa.MpesaUnsure:
        # The prompt may be on the phone. Keep waiting: the callback is matched by
        # phone and amount, and the payment expires on its own if nothing comes.
        logger.warning('STK push %s: no answer from Safaricom; waiting for a callback', payment.pk)
        return payment
    except mpesa.MpesaError as exc:
        payment.status = MpesaPayment.Status.FAILED
        payment.result_desc = str(exc)[:255]
        payment.save(update_fields=['status', 'result_desc', 'updated_at'])
        raise BillingError(_push_refused_message(exc), 'mpesa_refused', status_code=502,
                           payment=payment_payload(payment))
    MpesaPayment.objects.filter(pk=payment.pk, checkout_request_id__isnull=True).update(
        merchant_request_id=ids['merchant_request_id'], checkout_request_id=ids['checkout_request_id'],
        updated_at=timezone.now(),
    )
    payment.refresh_from_db()
    return payment


def _push_refused_message(exc):
    text = str(exc).lower()
    if 'transaction is already in process' in text or 'unable to lock subscriber' in text:
        return 'Another M-Pesa prompt is open on this phone. Close it, wait a minute, then try again.'
    if 'invalid phonenumber' in text or 'invalid msisdn' in text:
        return 'M-Pesa did not accept that number. Check it and try again.'
    return "M-Pesa couldn't send the prompt just now. Please try again in a minute."


def _apply(payment):
    """Extend the owner's subscription for a paid payment, exactly once.

    The caller holds the payment row locked. Paying for the plan you are on adds 30
    days to the end of what is left. Paying for a different plan starts it today and
    carries the unused days of the old plan over at their value, so nobody loses what
    they paid for by upgrading.
    """
    if payment.applied or payment.owner_id is None:
        return
    plan = get_plan(payment.plan)
    now = timezone.now()
    sub, _ = Subscription.objects.select_for_update().get_or_create(
        owner_id=payment.owner_id, defaults={'plan': plan.code})
    period = timedelta(days=PERIOD_DAYS)
    if sub.on_early_access(now) and sub.early_access_until and (
            not sub.paid_until or sub.paid_until < sub.early_access_until):
        # Paying during early access: the paid month starts when it ends.
        sub.paid_until = sub.early_access_until + period
    elif not sub.paid_until and sub.trial_until and sub.trial_until > now:
        # Paying during the free days: the paid month starts when they end, so
        # paying early never costs the owner their trial.
        sub.paid_until = sub.trial_until + period
    elif sub.paid_until and sub.paid_until > now:
        if sub.plan == plan.code:
            sub.paid_until = sub.paid_until + period
        else:
            old = get_plan(sub.plan)
            left = sub.paid_until - now
            carried = left * (old.price / plan.price) if old else timedelta(0)
            sub.paid_until = now + period + carried
    else:
        sub.paid_until = now + period
    sub.plan = plan.code
    if payment.is_first_month_offer:
        sub.first_month_offer_used = True
        owner = payment.owner
        FirstMonthOffer.objects.get_or_create(
            payment=payment, defaults={'owner': owner, 'phone': payment.phone, 'email': owner.email.lower()})
    sub.save()
    payment.applied = True
    payment.save(update_fields=['applied', 'updated_at'])


def _mark_paid(payment, receipt='', when=None):
    if payment.status != MpesaPayment.Status.PAID:
        payment.status = MpesaPayment.Status.PAID
        payment.result_code = 0
        payment.paid_at = when or timezone.now()
    if receipt and not payment.receipt_number:
        payment.receipt_number = receipt
    payment.save()
    _apply(payment)


def _mark_unpaid(payment, result_code, result_desc):
    if payment.status == MpesaPayment.Status.PAID:
        return
    payment.status = (MpesaPayment.Status.CANCELLED if result_code in CANCELLED_CODES
                      else MpesaPayment.Status.FAILED)
    payment.result_code = result_code
    payment.result_desc = (result_desc or '')[:255]
    payment.save()


def _metadata(stk):
    items = (stk.get('CallbackMetadata') or {}).get('Item') or []
    return {item.get('Name'): item.get('Value') for item in items if isinstance(item, dict)}


def handle_callback(body):
    """Record Safaricom's STK callback and settle the payment it belongs to.

    Safe to receive twice, out of order, or after a status check already settled it.
    """
    stk = ((body or {}).get('Body') or {}).get('stkCallback') or {}
    checkout_id = str(stk.get('CheckoutRequestID') or '')
    try:
        result_code = int(stk.get('ResultCode'))
    except (TypeError, ValueError):
        result_code = None
    log = MpesaCallback.objects.create(checkout_request_id=checkout_id, result_code=result_code, payload=body or {})
    if not checkout_id or result_code is None:
        logger.warning('M-Pesa callback %s had no CheckoutRequestID or ResultCode', log.pk)
        return log
    meta = _metadata(stk) if result_code == 0 else {}

    with transaction.atomic():
        payment = MpesaPayment.objects.select_for_update().filter(checkout_request_id=checkout_id).first()
        if payment is None and result_code == 0:
            payment = _match_unsure(meta)
        if payment is None:
            logger.warning('M-Pesa callback %s matched no payment (checkout %s)', log.pk, checkout_id)
            return log
        log.payment = payment
        log.save(update_fields=['payment'])
        if result_code == 0:
            try:
                paid_amount = int(float(meta.get('Amount') or 0))
            except (TypeError, ValueError):
                paid_amount = 0
            if paid_amount and paid_amount < payment.amount:
                logger.error('Payment %s: paid KES %s, expected %s; not applied', payment.pk, paid_amount, payment.amount)
                _mark_unpaid(payment, -2, f'Paid KES {paid_amount}, expected {payment.amount}')
                return log
            _mark_paid(payment, receipt=str(meta.get('MpesaReceiptNumber') or ''))
        else:
            _mark_unpaid(payment, result_code, str(stk.get('ResultDesc') or ''))
    return log


def _match_unsure(meta):
    """A success for a push whose answer we never got: find it by phone and amount."""
    phone = mpesa_phone(str(meta.get('PhoneNumber') or ''))
    try:
        amount = int(float(meta.get('Amount') or 0))
    except (TypeError, ValueError):
        return None
    if not phone or not amount:
        return None
    payment = MpesaPayment.objects.select_for_update().filter(
        checkout_request_id__isnull=True, phone=phone, amount=amount,
        created_at__gte=timezone.now() - UNSURE_MATCH_WINDOW,
    ).exclude(status=MpesaPayment.Status.PAID).order_by('created_at').first()
    return payment


def refresh_payment(payment, now=None):
    """Settle a pending payment from Safaricom's side if the callback is late.

    Cheap to call on every poll: it only asks Safaricom when the payment is old
    enough and was not checked in the last few seconds.
    """
    now = now or timezone.now()
    if payment.status != MpesaPayment.Status.PENDING:
        return payment
    age = now - payment.created_at
    due = age >= FIRST_CHECK_AFTER and (payment.last_checked_at is None or now - payment.last_checked_at >= CHECK_EVERY)
    if payment.checkout_request_id and (due or age >= PAYMENT_EXPIRES_AFTER):
        MpesaPayment.objects.filter(pk=payment.pk).update(last_checked_at=now)
        try:
            result = mpesa.stk_query(payment.checkout_request_id)
        except mpesa.MpesaError as exc:
            logger.info('Status check for payment %s failed: %s', payment.pk, exc.code)
            result = None
        if result is not None:
            with transaction.atomic():
                locked = MpesaPayment.objects.select_for_update().get(pk=payment.pk)
                if locked.status == MpesaPayment.Status.PENDING:
                    if result['result_code'] == 0:
                        _mark_paid(locked)
                    else:
                        _mark_unpaid(locked, result['result_code'], result['result_desc'])
            payment.refresh_from_db()
            return payment
    if age >= PAYMENT_EXPIRES_AFTER:
        MpesaPayment.objects.filter(pk=payment.pk, status=MpesaPayment.Status.PENDING).update(
            status=MpesaPayment.Status.EXPIRED, updated_at=now)
    payment.refresh_from_db()
    return payment


def reconcile_pending(limit=50):
    """For the scheduler: settle payments whose callback never came. Returns how many changed."""
    changed = 0
    cutoff = timezone.now() - FIRST_CHECK_AFTER
    for payment in MpesaPayment.objects.filter(status=MpesaPayment.Status.PENDING, created_at__lte=cutoff)[:limit]:
        before = payment.status
        if refresh_payment(payment).status != before:
            changed += 1
    return changed
