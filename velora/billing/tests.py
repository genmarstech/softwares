import logging
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import Business, BusinessStaff

from . import mpesa, services
from .models import FirstMonthOffer, MpesaCallback, MpesaPayment, Subscription

User = get_user_model()

MPESA = dict(
    VELORA_PAYWALL_ENABLED=True,
    MPESA_BASE_URL='https://sandbox.example',
    MPESA_CONSUMER_KEY='key', MPESA_CONSUMER_SECRET='secret', MPESA_PASSKEY='passkey',
    MPESA_SHORT_CODE='174379', MPESA_TILL_NUMBER='', MPESA_TRANSACTION_TYPE='CustomerPayBillOnline',
    MPESA_CALLBACK_BASE_URL='https://api.example', MPESA_CALLBACK_SECRET='s3cret',
)


def success_callback(checkout_id, amount, phone='254712345678', receipt='TKA1B2C3D4'):
    return {'Body': {'stkCallback': {
        'MerchantRequestID': 'm-1', 'CheckoutRequestID': checkout_id, 'ResultCode': 0,
        'ResultDesc': 'The service request is processed successfully.',
        'CallbackMetadata': {'Item': [
            {'Name': 'Amount', 'Value': amount}, {'Name': 'MpesaReceiptNumber', 'Value': receipt},
            {'Name': 'TransactionDate', 'Value': 20261130120000}, {'Name': 'PhoneNumber', 'Value': int(phone)},
        ]},
    }}}


def failed_callback(checkout_id, code=1032, desc='Request cancelled by user'):
    return {'Body': {'stkCallback': {
        'MerchantRequestID': 'm-1', 'CheckoutRequestID': checkout_id, 'ResultCode': code, 'ResultDesc': desc}}}


@override_settings(**MPESA)
class BillingTestCase(TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        cache.clear()
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Wanjiru',
                                              phone_number='0712345678')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.pushes = 0
        patcher = mock.patch.object(mpesa, 'stk_push', side_effect=self.fake_push)
        self.stk_push = patcher.start()
        self.addCleanup(patcher.stop)

    def fake_push(self, **kwargs):
        self.pushes += 1
        return {'merchant_request_id': f'm-{self.pushes}', 'checkout_request_id': f'ws_CO_{self.pushes}'}

    def subscribe(self, owner=None, plan='basic', days=30):
        return Subscription.objects.update_or_create(
            owner=owner or self.owner,
            defaults={'plan': plan, 'paid_until': timezone.now() + timedelta(days=days)})[0]

    def make_business(self, name='Glow Salon', owner=None):
        return Business.objects.create(
            business_owner=owner or self.owner, business_name=name, business_description='Hair',
            whatsapp_number='0712345678', business_email='glow@example.com')

    def pay(self, plan='standard', phone='0712345678', **extra):
        return self.client.post('/billing/checkout/', {
            'plan': plan, 'phone': phone, 'request_id': str(uuid.uuid4()), **extra}, format='json')

    def callback(self, body, secret='s3cret'):
        return APIClient().post(f'/billing/stk/hook/{secret}/', body, format='json')


class PaywallTests(BillingTestCase):
    def test_plans_are_public(self):
        response = APIClient().get('/billing/plans/')
        self.assertEqual(response.status_code, 200)
        prices = {p['code']: (p['price'], p['first_month_price']) for p in response.data['plans']}
        self.assertEqual(prices, {'basic': (400, None), 'standard': (750, 350), 'premium': (1000, 350)})

    def test_workspace_needs_a_paid_plan(self):
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)
        self.assertEqual(self.client.get('/bn/business/').data['detail'].code, 'subscription_required')
        Subscription.objects.create(owner=self.owner, plan='basic')  # chosen, never paid
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)
        self.subscribe()
        self.assertEqual(self.client.get('/bn/business/').status_code, 200)

    def test_grace_days_then_locked(self):
        self.subscribe(days=-2)
        self.assertEqual(self.client.get('/bn/business/').status_code, 200)
        self.subscribe(days=-4)
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)

    def test_scoped_pages_are_gated_too(self):
        business = self.make_business()
        self.assertEqual(self.client.get('/bn/staff/', {'business': business.id}).status_code, 402)
        self.subscribe()
        self.assertEqual(self.client.get('/bn/staff/', {'business': business.id}).status_code, 200)

    def test_summary(self):
        data = self.client.get('/billing/subscription/').data
        self.assertEqual(data['state'], 'none')
        self.assertFalse(data['has_access'])
        self.assertTrue(data['offer_available'])
        self.assertEqual(data['phone'], '254712345678')


class LimitTests(BillingTestCase):
    def create_business(self, name):
        return self.client.post('/bn/business/', {
            'business_name': name, 'business_description': 'Hair', 'business_category': 'SC',
            'whatsapp_number': '0712345678', 'business_email': 'a@example.com'}, format='json')

    def test_basic_allows_two_businesses(self):
        self.subscribe(plan='basic')
        self.assertEqual(self.create_business('One').status_code, 201)
        self.assertEqual(self.create_business('Two').status_code, 201)
        response = self.create_business('Three')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'plan_limit')
        self.assertIn('Upgrade to Standard', response.data['detail'])
        self.subscribe(plan='standard')
        self.assertEqual(self.create_business('Three').status_code, 201)

    def test_basic_allows_five_staff_per_business(self):
        self.subscribe(plan='basic')
        business = self.make_business()
        for i in range(5):
            BusinessStaff.objects.create(business=business, staff_name=f'S{i}', staff_email=f's{i}@x.com', id_number=str(i))
        response = self.client.post('/bn/staff/', {
            'business': business.id, 'staff_name': 'Amina', 'staff_email': 'amina@x.com', 'id_number': '99'},
            format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['limit'], 'staff')


class OfferTests(BillingTestCase):
    def test_first_month_is_350_on_standard_and_premium_only(self):
        self.assertEqual(services.quote(self.owner, services.get_plan('standard')), (350, True))
        self.assertEqual(services.quote(self.owner, services.get_plan('premium')), (350, True))
        self.assertEqual(services.quote(self.owner, services.get_plan('basic')), (400, False))

    def test_offer_is_once_per_phone_across_accounts(self):
        FirstMonthOffer.objects.create(owner=None, phone='254799000111', email='old@example.com')
        second = User.objects.create_user('new@example.com', 'pass-12345', full_name='New')
        standard = services.get_plan('standard')
        self.assertEqual(services.quote(second, standard, '0799 000 111'), (750, False))
        self.assertEqual(services.quote(second, standard, '0700 000 000'), (350, True))
        second.phone_number = '+254799000111'
        self.assertEqual(services.quote(second, standard, '0700 000 000'), (750, False))

    def test_offer_is_once_per_email(self):
        FirstMonthOffer.objects.create(owner=None, phone='254799000111', email='OWNER@example.com')
        self.assertEqual(services.quote(self.owner, services.get_plan('standard'), '0700000000'), (750, False))

    def test_checkout_refuses_a_price_the_owner_was_not_shown(self):
        FirstMonthOffer.objects.create(owner=None, phone='254712345678', email='x@example.com')
        response = self.pay('standard', expected_amount=350)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['code'], 'price_changed')
        self.assertEqual(response.data['amount'], 750)
        self.assertEqual(self.pushes, 0)


class CheckoutTests(BillingTestCase):
    def test_checkout_sends_one_push_and_records_it(self):
        response = self.pay('standard', expected_amount=350)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['amount'], 350)
        self.assertEqual(response.data['status'], 'pending')
        kwargs = self.stk_push.call_args.kwargs
        self.assertEqual(kwargs['phone'], '254712345678')
        self.assertEqual(kwargs['amount'], 350)
        self.assertEqual(kwargs['callback_url'], 'https://api.example/billing/stk/hook/s3cret/')
        self.assertEqual(Subscription.objects.get(owner=self.owner).plan, 'standard')

    def test_same_request_id_is_not_charged_twice(self):
        body = {'plan': 'basic', 'phone': '0712345678', 'request_id': str(uuid.uuid4())}
        first = self.client.post('/billing/checkout/', body, format='json')
        again = self.client.post('/billing/checkout/', body, format='json')
        self.assertEqual(first.data['id'], again.data['id'])
        self.assertEqual(self.pushes, 1)

    def test_a_second_press_while_waiting_is_refused(self):
        first = self.pay('basic')
        second = self.pay('basic')
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.data['code'], 'payment_in_progress')
        self.assertEqual(second.data['payment']['id'], first.data['id'])
        self.assertEqual(self.pushes, 1)

    def test_bad_phone(self):
        response = self.pay('basic', phone='12345')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'invalid_phone')

    def test_refused_push_fails_the_payment(self):
        self.stk_push.side_effect = mpesa.MpesaError('Unable to lock subscriber, a transaction is already in process', '500.001.1001')
        response = self.pay('basic')
        self.assertEqual(response.status_code, 502)
        self.assertIn('Another M-Pesa prompt', response.data['detail'])
        self.assertEqual(MpesaPayment.objects.get().status, 'failed')
        # Not stuck: the next press sends a new prompt.
        self.stk_push.side_effect = self.fake_push
        self.assertEqual(self.pay('basic').status_code, 201)

    @override_settings(MPESA_CONSUMER_KEY='')
    def test_not_configured(self):
        self.assertEqual(self.pay('basic').status_code, 503)


class CallbackTests(BillingTestCase):
    def test_wrong_secret_is_404_and_changes_nothing(self):
        payment_id = self.pay('standard').data['id']
        self.assertEqual(self.callback(success_callback('ws_CO_1', 350), secret='guess').status_code, 404)
        self.assertEqual(MpesaPayment.objects.get(pk=payment_id).status, 'pending')

    def test_success_switches_the_plan_on_once(self):
        payment_id = self.pay('standard').data['id']
        response = self.callback(success_callback('ws_CO_1', 350))
        self.assertEqual(response.data, {'ResultCode': 0, 'ResultDesc': 'Accepted'})
        payment = MpesaPayment.objects.get(pk=payment_id)
        self.assertEqual((payment.status, payment.receipt_number, payment.applied), ('paid', 'TKA1B2C3D4', True))
        sub = Subscription.objects.get(owner=self.owner)
        paid_until = sub.paid_until
        self.assertAlmostEqual((paid_until - timezone.now()).days, 29, delta=1)
        self.assertTrue(sub.first_month_offer_used)
        self.assertTrue(FirstMonthOffer.objects.filter(phone='254712345678', email='owner@example.com').exists())
        # Safaricom repeats itself: nothing more happens.
        self.callback(success_callback('ws_CO_1', 350))
        self.assertEqual(Subscription.objects.get(owner=self.owner).paid_until, paid_until)
        self.assertEqual(MpesaCallback.objects.count(), 2)
        self.assertEqual(self.client.get('/bn/business/').status_code, 200)
        # And the offer is gone for the next month.
        self.assertEqual(services.quote(self.owner, services.get_plan('standard')), (750, False))

    def test_cancelled_on_phone(self):
        payment_id = self.pay('basic').data['id']
        self.callback(failed_callback('ws_CO_1'))
        data = self.client.get(f'/billing/payments/{payment_id}/').data
        self.assertEqual(data['status'], 'cancelled')
        self.assertEqual(data['message'], 'The payment was cancelled on the phone.')
        self.assertFalse(data['billing']['has_access'])

    def test_late_success_after_we_gave_up_still_counts(self):
        payment_id = self.pay('basic').data['id']
        MpesaPayment.objects.filter(pk=payment_id).update(status='expired')
        self.callback(success_callback('ws_CO_1', 400))
        self.assertEqual(MpesaPayment.objects.get(pk=payment_id).status, 'paid')
        self.assertTrue(Subscription.objects.get(owner=self.owner).has_access())

    def test_failure_after_success_does_not_undo_it(self):
        self.pay('basic')
        self.callback(success_callback('ws_CO_1', 400))
        self.callback(failed_callback('ws_CO_1', 1037, 'timeout'))
        self.assertEqual(MpesaPayment.objects.get().status, 'paid')

    def test_short_payment_is_not_applied(self):
        self.pay('premium')  # 350 with the offer
        self.callback(success_callback('ws_CO_1', 1))
        self.assertFalse(Subscription.objects.get(owner=self.owner).has_access())

    def test_unsure_push_is_matched_by_phone_and_amount(self):
        self.stk_push.side_effect = mpesa.MpesaUnsure('timeout', 'timeout')
        response = self.pay('basic')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'pending')
        self.callback(success_callback('ws_CO_unknown', 400))
        self.assertEqual(MpesaPayment.objects.get().status, 'paid')

    def test_unmatched_callback_is_kept_for_reconciliation(self):
        self.callback(success_callback('ws_CO_nobody', 400, phone='254700000001'))
        log = MpesaCallback.objects.get()
        self.assertIsNone(log.payment)
        self.assertEqual(log.checkout_request_id, 'ws_CO_nobody')


class RefreshTests(BillingTestCase):
    def age(self, payment_id, seconds):
        MpesaPayment.objects.filter(pk=payment_id).update(created_at=timezone.now() - timedelta(seconds=seconds))

    def test_no_check_before_the_customer_could_answer(self):
        payment_id = self.pay('basic').data['id']
        with mock.patch.object(mpesa, 'stk_query') as query:
            self.client.get(f'/billing/payments/{payment_id}/')
        query.assert_not_called()

    def test_status_check_settles_a_missing_callback(self):
        payment_id = self.pay('basic').data['id']
        self.age(payment_id, 30)
        with mock.patch.object(mpesa, 'stk_query', return_value={'result_code': 0, 'result_desc': 'ok'}):
            data = self.client.get(f'/billing/payments/{payment_id}/').data
        self.assertEqual(data['status'], 'paid')
        self.assertTrue(data['billing']['has_access'])

    def test_checks_are_spaced_out(self):
        payment_id = self.pay('basic').data['id']
        self.age(payment_id, 30)
        with mock.patch.object(mpesa, 'stk_query', return_value=None) as query:
            self.client.get(f'/billing/payments/{payment_id}/')
            self.client.get(f'/billing/payments/{payment_id}/')
        self.assertEqual(query.call_count, 1)

    def test_expires_when_nothing_comes(self):
        payment_id = self.pay('basic').data['id']
        self.age(payment_id, 200)
        with mock.patch.object(mpesa, 'stk_query', return_value=None):
            data = self.client.get(f'/billing/payments/{payment_id}/').data
        self.assertEqual(data['status'], 'expired')
        # The owner can try again straight away.
        self.assertEqual(self.pay('basic').status_code, 201)

    def test_scheduler_reconciles(self):
        payment_id = self.pay('basic').data['id']
        self.age(payment_id, 30)
        with mock.patch.object(mpesa, 'stk_query', return_value={'result_code': 1032, 'result_desc': 'cancelled'}):
            self.assertEqual(services.reconcile_pending(), 1)
        self.assertEqual(MpesaPayment.objects.get().status, 'cancelled')

    def test_query_error_keeps_waiting(self):
        payment_id = self.pay('basic').data['id']
        self.age(payment_id, 30)
        with mock.patch.object(mpesa, 'stk_query', side_effect=mpesa.MpesaError('down', 'unreachable')):
            data = self.client.get(f'/billing/payments/{payment_id}/').data
        self.assertEqual(data['status'], 'pending')


class PeriodTests(BillingTestCase):
    def paid(self, plan):
        payment = MpesaPayment.objects.create(owner=self.owner, request_id=uuid.uuid4(), plan=plan,
                                              amount=1, phone='254712345678', checkout_request_id=str(uuid.uuid4()))
        services._mark_paid(payment, receipt=uuid.uuid4().hex[:10])
        return Subscription.objects.get(owner=self.owner)

    def test_renewal_adds_to_what_is_left(self):
        sub = self.subscribe(plan='basic', days=10)
        before = sub.paid_until
        self.assertEqual(self.paid('basic').paid_until, before + timedelta(days=30))

    def test_upgrade_carries_unused_days_over_at_their_value(self):
        self.subscribe(plan='basic', days=15)  # 15 days of 400/month = 8 days of 750/month
        sub = self.paid('standard')
        self.assertEqual(sub.plan, 'standard')
        self.assertAlmostEqual((sub.paid_until - timezone.now()).total_seconds() / 86400, 38, delta=0.1)

    def test_lapsed_starts_today(self):
        self.subscribe(plan='basic', days=-10)
        sub = self.paid('basic')
        self.assertAlmostEqual((sub.paid_until - timezone.now()).total_seconds() / 86400, 30, delta=0.1)


@override_settings(**MPESA)
class DarajaClientTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_push_payload_and_token_refresh(self):
        calls = []

        def http(method, path, payload=None, headers=None, timeout=None):
            calls.append((path, payload, headers))
            if path.startswith('/oauth'):
                return 200, {'access_token': f'tok{len(calls)}', 'expires_in': '3599'}
            if len([c for c in calls if 'stkpush' in c[0]]) == 1:
                return 401, {'errorCode': '404.001.03', 'errorMessage': 'Invalid Access Token'}
            return 200, {'ResponseCode': '0', 'MerchantRequestID': 'm', 'CheckoutRequestID': 'ws_CO_9'}

        with mock.patch.object(mpesa, '_http', side_effect=http):
            ids = mpesa.stk_push(phone='254712345678', amount=400, callback_url='https://x/cb/',
                                 reference='Velora', description='Velora Basic plan')
        self.assertEqual(ids['checkout_request_id'], 'ws_CO_9')
        pushes = [c for c in calls if 'stkpush' in c[0]]
        self.assertEqual(len(pushes), 2)  # retried once with a fresh token
        body = pushes[-1][1]
        self.assertEqual(body['PartyB'], '174379')
        self.assertEqual(body['TransactionDesc'], 'Velora Basic')
        self.assertNotIn('passkey', str(body))

    @override_settings(MPESA_TRANSACTION_TYPE='CustomerBuyGoodsOnline', MPESA_TILL_NUMBER='555555')
    def test_buy_goods_pays_the_till(self):
        with mock.patch.object(mpesa, '_http', side_effect=[
            (200, {'access_token': 't', 'expires_in': '3599'}),
            (200, {'ResponseCode': '0', 'MerchantRequestID': 'm', 'CheckoutRequestID': 'c'}),
        ]) as http:
            mpesa.stk_push(phone='254712345678', amount=1, callback_url='u', reference='r', description='d')
        body = http.call_args_list[1].args[2]
        self.assertEqual((body['BusinessShortCode'], body['PartyB']), ('174379', '555555'))

    def test_timeout_is_unsure_and_not_resent(self):
        with mock.patch.object(mpesa, '_http', side_effect=[
            (200, {'access_token': 't', 'expires_in': '3599'}), TimeoutError('read timed out'),
        ]) as http:
            with self.assertRaises(mpesa.MpesaUnsure):
                mpesa.stk_push(phone='254712345678', amount=1, callback_url='u', reference='r', description='d')
        self.assertEqual(http.call_count, 2)

    def test_query_while_processing(self):
        with mock.patch.object(mpesa, '_http', side_effect=[
            (200, {'access_token': 't', 'expires_in': '3599'}),
            (500, {'errorCode': '500.001.1001', 'errorMessage': 'The transaction is being processed'}),
        ]):
            self.assertIsNone(mpesa.stk_query('ws_CO_1'))


class TrialTests(BillingTestCase):
    def test_skip_opens_the_workspace_for_seven_days_once(self):
        response = self.client.post('/billing/trial/', {'plan': 'standard'}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['state'], 'trial')
        self.assertFalse(response.data['trial_available'])
        self.assertTrue(response.data['offer_available'])
        self.assertEqual(self.client.get('/bn/business/').status_code, 200)
        again = self.client.post('/billing/trial/', {'plan': 'premium'}, format='json')
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.data['code'], 'trial_used')

    def test_trial_keeps_the_plan_limits(self):
        self.client.post('/billing/trial/', {'plan': 'basic'}, format='json')
        self.make_business('One')
        self.make_business('Two')
        response = self.client.post('/bn/business/', {
            'business_name': 'Three', 'business_description': 'Hair', 'business_category': 'SC',
            'whatsapp_number': '0712345678', 'business_email': 'a@example.com'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_workspace_closes_when_the_trial_ends(self):
        self.client.post('/billing/trial/', {'plan': 'basic'}, format='json')
        Subscription.objects.filter(owner=self.owner).update(trial_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)
        self.assertEqual(self.client.get('/billing/subscription/').data['state'], 'expired')

    def test_paying_during_the_trial_keeps_the_free_days(self):
        self.client.post('/billing/trial/', {'plan': 'standard'}, format='json')
        trial_until = Subscription.objects.get(owner=self.owner).trial_until
        self.pay('standard', expected_amount=350)
        self.callback(success_callback('ws_CO_1', 350))
        sub = Subscription.objects.get(owner=self.owner)
        self.assertEqual(sub.state(), 'active')
        self.assertEqual(sub.paid_until, trial_until + timedelta(days=30))


class ComplimentaryTests(BillingTestCase):
    def test_owners_from_before_the_paywall_are_marked_until_they_pay(self):
        self.subscribe(plan='basic', days=14)  # what migration 0002 gives them
        self.assertTrue(self.client.get('/billing/subscription/').data['complimentary'])
        self.pay('basic')
        self.callback(success_callback('ws_CO_1', 400))
        self.assertFalse(self.client.get('/billing/subscription/').data['complimentary'])

    def test_trial_is_not_complimentary(self):
        self.client.post('/billing/trial/', {'plan': 'basic'}, format='json')
        self.assertFalse(self.client.get('/billing/subscription/').data['complimentary'])


class EarlyAccessTests(BillingTestCase):
    def invite(self, **fields):
        from .models import EarlyAccessInvite
        return EarlyAccessInvite.objects.create(label='Friends & family', **fields)

    def claim(self, code, client=None):
        return (client or self.client).post('/billing/early-access/claim/', {'code': code}, format='json')

    def test_admin_grant_opens_the_workspace_without_paying(self):
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)
        services.grant_early_access(self.owner)
        self.assertEqual(self.client.get('/bn/business/').status_code, 200)
        data = self.client.get('/billing/subscription/').data
        self.assertEqual(data['state'], 'early_access')
        self.assertTrue(data['early_access'])
        self.assertIsNone(data['early_access_until'])
        self.assertEqual(data['plan']['code'], 'premium')  # every feature: the biggest plan's limits

    def test_early_access_gets_premium_limits(self):
        services.grant_early_access(self.owner)
        for i in range(10):
            self.make_business(f'B{i}')
        response = self.client.post('/bn/business/', {
            'business_name': 'Eleven', 'business_description': 'Hair', 'business_category': 'SC',
            'whatsapp_number': '0712345678', 'business_email': 'a@example.com'}, format='json')
        self.assertEqual(response.status_code, 403)
        services.end_early_access(self.owner)
        self.assertEqual(self.client.get('/bn/business/').status_code, 402)

    def test_ends_on_its_date_and_falls_back_to_the_paid_plan(self):
        self.subscribe(plan='basic', days=10)
        services.grant_early_access(self.owner, until=timezone.now() - timedelta(minutes=1))
        data = self.client.get('/billing/subscription/').data
        self.assertEqual(data['state'], 'active')
        self.assertFalse(data['early_access'])
        self.assertEqual(data['plan']['code'], 'basic')

    def test_link_info_is_public(self):
        invite = self.invite(access_days=60)
        data = APIClient().get(f'/billing/early-access/{invite.code}/').data
        self.assertTrue(data['valid'])
        self.assertEqual(data['access_days'], 60)
        self.assertNotIn('label', data)
        self.assertEqual(APIClient().get('/billing/early-access/nope/').data['code'], 'not_found')

    def test_signing_up_with_a_link_gives_early_access(self):
        invite = self.invite(access_days=30)
        response = self.claim(invite.code)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['state'], 'early_access')
        sub = Subscription.objects.get(owner=self.owner)
        self.assertEqual(sub.early_access_invite, invite)
        self.assertAlmostEqual((sub.early_access_until - timezone.now()).days, 29, delta=1)
        invite.refresh_from_db()
        self.assertEqual(invite.uses, 1)
        # A retry counts once.
        self.assertEqual(self.claim(invite.code).status_code, 200)
        invite.refresh_from_db()
        self.assertEqual(invite.uses, 1)

    def test_expired_revoked_and_used_up_links_are_refused(self):
        expired = self.invite(expires_at=timezone.now() - timedelta(hours=1))
        revoked = self.invite(revoked=True)
        full = self.invite(max_uses=1)
        other = User.objects.create_user('other@example.com', 'pass-12345', full_name='Other')
        other_client = APIClient()
        other_client.force_authenticate(other)
        self.assertEqual(self.claim(full.code, other_client).status_code, 200)
        for invite, code in ((expired, 'expired'), (revoked, 'revoked'), (full, 'used_up')):
            response = self.claim(invite.code)
            self.assertEqual(response.status_code, 410)
            self.assertEqual(response.data['code'], code)
        self.assertEqual(self.claim('missing').status_code, 404)
        self.assertFalse(Subscription.objects.filter(owner=self.owner).exists())

    def test_a_second_link_never_shortens_it(self):
        services.grant_early_access(self.owner)  # no end date
        self.claim(self.invite(access_days=7).code)
        self.assertIsNone(Subscription.objects.get(owner=self.owner).early_access_until)

    def test_claim_needs_sign_in(self):
        self.assertEqual(self.claim(self.invite().code, APIClient()).status_code, 403)

    def test_paying_during_early_access_starts_when_it_ends(self):
        until = timezone.now() + timedelta(days=10)
        services.grant_early_access(self.owner, until=until)
        payment = MpesaPayment.objects.create(
            owner=self.owner, request_id=uuid.uuid4(), plan='basic', amount=400, phone='254712345678')
        services._mark_paid(payment, receipt='TKX1')
        sub = Subscription.objects.get(owner=self.owner)
        self.assertEqual(sub.paid_until, until + timedelta(days=30))
        self.assertEqual(sub.state(), 'early_access')
