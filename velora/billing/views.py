import hmac
import logging
import uuid

from django.http import Http404
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import services
from .models import MpesaPayment
from .plans import GRACE_DAYS, PERIOD_DAYS, PLANS, get_plan

logger = logging.getLogger('velora.billing')


def _error(exc):
    body = {'detail': str(exc.detail), 'code': exc.code, **exc.extra}
    return Response(body, status=exc.status_code)


class PlansView(APIView):
    """GET: the tiers, for the public Pricing page and the plan picker."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({
            'plans': [plan.as_dict() for plan in PLANS.values()],
            'period_days': PERIOD_DAYS,
            'grace_days': GRACE_DAYS,
        })


class SubscriptionView(APIView):
    """GET: the owner's plan, whether the workspace is open, and recent payments."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payments = MpesaPayment.objects.filter(owner=request.user)[:10]
        return Response({
            **services.billing_summary(request.user),
            'payments': [services.payment_payload(p) for p in payments],
        })


class QuoteView(APIView):
    """GET ?plan=&phone=: what this owner would pay, so the button shows the real amount."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        plan = get_plan(request.query_params.get('plan') or '')
        if plan is None:
            return Response({'detail': 'Choose Basic, Standard or Premium.', 'code': 'invalid_plan'},
                            status=status.HTTP_400_BAD_REQUEST)
        amount, is_offer = services.quote(request.user, plan, request.query_params.get('phone') or '')
        return Response({'plan': plan.code, 'amount': amount, 'is_first_month_offer': is_offer,
                         'regular_price': plan.price})


class EarlyAccessInviteView(APIView):
    """GET: whether an early access link still works, for its public page."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'early_access'

    def get(self, request, code):
        return Response(services.invite_info(code))


class EarlyAccessClaimView(APIView):
    """POST {code}: the signed-in owner joins early access with a link."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'early_access'

    def post(self, request):
        try:
            services.claim_invite(request.user, request.data.get('code') or '')
        except services.BillingError as exc:
            return _error(exc)
        return Response(services.billing_summary(request.user), status=status.HTTP_200_OK)


class TrialView(APIView):
    """POST {plan}: skip paying for now. The plan runs free for a few days, once."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            services.start_trial(request.user, request.data.get('plan') or '')
        except services.BillingError as exc:
            return _error(exc)
        return Response(services.billing_summary(request.user), status=status.HTTP_201_CREATED)


class CheckoutView(APIView):
    """POST {plan, phone, request_id, expected_amount?}: send the M-Pesa prompt.

    ``request_id`` is a UUID the browser makes per press of Pay; sending it again
    returns the same payment. ``expected_amount`` is the price the owner was shown:
    if it no longer holds (the number already used the offer) nothing is charged and
    the answer is 409 ``price_changed`` with the real amount.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'billing_checkout'

    def post(self, request):
        try:
            request_id = uuid.UUID(str(request.data.get('request_id') or ''))
        except ValueError:
            return Response({'detail': 'Missing request_id.', 'code': 'invalid_request'},
                            status=status.HTTP_400_BAD_REQUEST)
        expected = request.data.get('expected_amount')
        try:
            expected = int(expected) if expected not in (None, '') else None
        except (TypeError, ValueError):
            expected = None
        try:
            payment = services.checkout(
                request.user, plan_code=request.data.get('plan') or '', phone=request.data.get('phone') or '',
                request_id=request_id, expected_amount=expected, request=request,
            )
        except services.BillingError as exc:
            return _error(exc)
        return Response(services.payment_payload(payment), status=status.HTTP_201_CREATED)


class PaymentStatusView(APIView):
    """GET: where a payment stands. Polled every few seconds while the prompt is open."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        payment = MpesaPayment.objects.filter(owner=request.user, pk=pk).first()
        if payment is None:
            raise Http404
        payment = services.refresh_payment(payment)
        return Response({
            **services.payment_payload(payment),
            'billing': services.billing_summary(request.user),
        })


class StkCallbackView(APIView):
    """POST from Safaricom with the result of an STK push.

    No session and no CSRF: Safaricom is the caller. The secret in the path is what
    keeps strangers out (Daraja does not sign callbacks), and a wrong one is a 404, as
    if the address did not exist. Safaricom is always answered "accepted", even when
    we could not use the callback, because it does not retry; the status checks pick
    up anything missed.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, secret):
        if not hmac.compare_digest(str(secret), services.callback_secret()):
            raise Http404
        try:
            services.handle_callback(request.data if isinstance(request.data, dict) else {})
        except Exception:  # noqa: BLE001
            logger.exception('Could not process an M-Pesa callback')
        return Response({'ResultCode': 0, 'ResultDesc': 'Accepted'})
