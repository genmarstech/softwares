import base64
import json
import time
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from bookings.models import Customer
from bookings.tests import VeloraTestCase
from customers.models import CustomerAccount

from . import google

User = get_user_model()
CLIENT_ID = 'test-client.apps.googleusercontent.com'


def id_token(**claims):
    body = {
        'iss': 'https://accounts.google.com', 'aud': CLIENT_ID, 'exp': int(time.time()) + 600,
        'sub': 'g-123', 'email': 'owner@example.com', 'email_verified': True, 'name': 'Owner One', **claims,
    }
    payload = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b'=').decode()
    return f'eyJhbGciOiJSUzI1NiJ9.{payload}.signature'


@override_settings(GOOGLE_CLIENT_ID=CLIENT_ID, GOOGLE_CLIENT_SECRET='test-secret',
                   GOOGLE_REDIRECT_URI='', FRONTEND_URL='https://getvelora.co.ke')
class GoogleTestCase(VeloraTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.web = APIClient(enforce_csrf_checks=True)

    def start(self, **params):
        response = self.web.get('/idn/api/auth/google/start/', params)
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlparse(response['Location']).query)

    def callback(self, google_params, token=None, **extra):
        """Come back from Google with a code that the (mocked) token endpoint swaps for ``token``."""
        token = token or id_token()
        with mock.patch.object(google, '_post_form', return_value={'id_token': token}) as post:
            response = self.web.get('/idn/api/auth/google/callback/', {
                'code': 'the-code', 'state': google_params['state'][0], **extra,
            })
        self.token_request = post.call_args.args[1] if post.called else None
        self.assertEqual(response.status_code, 302)
        return response['Location']


class GoogleStartTests(GoogleTestCase):
    def test_sends_the_browser_to_google_with_state_and_pkce(self):
        params = self.start(**{'as': 'owner'})
        self.assertEqual(params['client_id'], [CLIENT_ID])
        self.assertEqual(params['redirect_uri'], ['http://testserver/idn/api/auth/google/callback/'])
        self.assertEqual(params['code_challenge_method'], ['S256'])
        self.assertIn('email', params['scope'][0])
        self.assertTrue(params['state'][0])

    @override_settings(GOOGLE_CLIENT_ID='', GOOGLE_CLIENT_SECRET='')
    def test_off_without_credentials(self):
        self.assertEqual(self.web.get('/idn/api/auth/google/start/').status_code, 404)
        self.assertEqual(self.web.get('/idn/api/auth/google/callback/').status_code, 404)
        self.assertFalse(self.web.get('/idn/api/auth/me/').json()['google_sign_in'])
        self.assertFalse(self.web.get('/cu/session/').json()['google_sign_in'])

    def test_session_endpoints_say_it_is_on(self):
        self.assertTrue(self.web.get('/idn/api/auth/me/').json()['google_sign_in'])
        self.assertTrue(self.web.get('/cu/session/').json()['google_sign_in'])

    def test_next_must_stay_on_our_site(self):
        for bad in ['https://evil.example', '//evil.example', '/\\evil.example', 'javascript:alert(1)']:
            params = self.start(**{'as': 'owner', 'next': bad})
            self.assertEqual(self.callback(params), 'https://getvelora.co.ke/businesses', bad)


class OwnerGoogleTests(GoogleTestCase):
    def test_existing_owner_signs_in(self):
        params = self.start(**{'as': 'owner', 'next': '/dashboard/glow-salon'})
        self.assertEqual(self.callback(params, id_token(email='Owner@Example.com')),
                         'https://getvelora.co.ke/dashboard/glow-salon')
        me = self.web.get('/idn/api/auth/me/').json()
        self.assertTrue(me['authenticated'])
        self.assertEqual(me['user']['email'], 'owner@example.com')
        # The code was swapped with our secret and the PKCE verifier.
        self.assertEqual(self.token_request['client_secret'], 'test-secret')
        self.assertTrue(self.token_request['code_verifier'])

    def test_unknown_email_creates_an_owner_without_a_password(self):
        params = self.start(**{'as': 'owner'})
        self.assertEqual(self.callback(params, id_token(email='new@example.com', name='New Person')),
                         'https://getvelora.co.ke/businesses')
        user = User.objects.get(email='new@example.com')
        self.assertEqual(user.full_name, 'New Person')
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_staff)
        self.assertTrue(self.web.get('/idn/api/auth/me/').json()['authenticated'])

    def test_unverified_email_is_refused(self):
        params = self.start(**{'as': 'owner'})
        location = self.callback(params, id_token(email_verified=False))
        self.assertEqual(location, 'https://getvelora.co.ke/login?google_error=unverified')
        self.assertFalse(self.web.get('/idn/api/auth/me/').json()['authenticated'])

    def test_inactive_owner_stays_out(self):
        self.owner.is_active = False
        self.owner.save()
        location = self.callback(self.start(**{'as': 'owner'}))
        self.assertEqual(location, 'https://getvelora.co.ke/login?google_error=inactive')
        self.assertFalse(self.web.get('/idn/api/auth/me/').json()['authenticated'])

    def test_token_for_another_app_is_refused(self):
        location = self.callback(self.start(**{'as': 'owner'}), id_token(aud='someone-else'))
        self.assertEqual(location, 'https://getvelora.co.ke/login?google_error=failed')

    def test_wrong_or_reused_state_is_refused(self):
        params = self.start(**{'as': 'owner'})
        forged = {'state': ['not-the-state']}
        self.assertEqual(self.callback(forged), 'https://getvelora.co.ke/login?google_error=expired')
        # The attempt is single-use: the real state no longer works after one try.
        self.assertEqual(self.callback(params), 'https://getvelora.co.ke/login?google_error=expired')
        self.assertFalse(self.web.get('/idn/api/auth/me/').json()['authenticated'])

    def test_cancel_on_google_goes_back_to_login(self):
        params = self.start(**{'as': 'owner'})
        location = self.callback(params, error='access_denied')
        self.assertEqual(location, 'https://getvelora.co.ke/login?google_error=cancelled')

    def test_google_owner_can_set_a_password_by_reset(self):
        self.callback(self.start(**{'as': 'owner'}), id_token(email='new@example.com'))
        user = User.objects.get(email='new@example.com')
        with mock.patch('identity.views.send_owner_reset_email') as send:
            APIClient().post('/idn/api/auth/password-reset/', {'email': 'new@example.com'}, format='json')
        send.assert_called_once_with(user)


class CustomerGoogleTests(GoogleTestCase):
    def setUp(self):
        super().setUp()
        self.account = CustomerAccount(phone_number='+254712345678', full_name='Wanjiru K', email='wanjiru@example.com')
        self.account.set_password('pass-12345')
        self.account.save()

    def customer_start(self, **params):
        return self.start(**{'as': 'customer', 'business': self.business.slug, **params})

    def session(self):
        return self.web.get('/cu/session/', {'business': self.business.slug}).json()

    def finish(self, **data):
        csrf = self.session()['csrfToken']
        return self.web.post('/cu/google/finish/', {'business': self.business.slug, **data},
                             format='json', HTTP_X_CSRFTOKEN=csrf)

    def test_matching_email_signs_in_and_joins(self):
        location = self.callback(self.customer_start(), id_token(email='wanjiru@example.com', sub='g-w'))
        self.assertEqual(location, f'https://getvelora.co.ke/book/{self.business.slug}')
        session = self.session()
        self.assertTrue(session['authenticated'])
        self.assertTrue(session['joined'])
        self.assertEqual(session['account']['phone_number'], '+254712345678')
        # Not signed in as a business owner.
        self.assertFalse(self.web.get('/idn/api/auth/me/').json()['authenticated'])
        self.account.refresh_from_db()
        self.assertEqual(self.account.google_sub, 'g-w')

    def test_linked_google_id_wins_over_a_changed_email(self):
        self.account.google_sub = 'g-w'
        self.account.email = 'changed@example.com'
        self.account.save()
        self.callback(self.customer_start(), id_token(email='wanjiru@example.com', sub='g-w'))
        self.assertEqual(self.session()['account']['id'], self.account.id)

    def test_new_customer_gives_a_phone_number_to_finish(self):
        location = self.callback(self.customer_start(next=f'/book/{self.business.slug}/account'),
                                 id_token(email='new@example.com', name='Achieng O', sub='g-new'))
        self.assertEqual(location, f'https://getvelora.co.ke/book/{self.business.slug}/account?google=finish')
        session = self.session()
        self.assertFalse(session['authenticated'])
        self.assertEqual(session['google_pending'], {'email': 'new@example.com', 'full_name': 'Achieng O'})

        done = self.finish(phone_number='0722 000 111')
        self.assertEqual(done.status_code, 200, done.content)
        self.assertTrue(done.json()['authenticated'])
        self.assertTrue(done.json()['joined'])
        account = CustomerAccount.objects.get(phone_number='+254722000111')
        self.assertEqual((account.full_name, account.email, account.google_sub), ('Achieng O', 'new@example.com', 'g-new'))
        self.assertFalse(account.check_password(''))
        self.assertTrue(Customer.objects.filter(business=self.business, account=account).exists())
        self.assertIsNone(self.session()['google_pending'])
        # Next time Google alone is enough.
        self.web.post('/cu/logout/', HTTP_X_CSRFTOKEN=self.session()['csrfToken'])
        self.callback(self.customer_start(), id_token(email='new@example.com', sub='g-new'))
        self.assertEqual(self.session()['account']['id'], account.id)

    def test_google_cannot_claim_someone_elses_number(self):
        self.callback(self.customer_start(), id_token(email='stranger@example.com', sub='g-s'))
        refused = self.finish(phone_number='0712 345 678')
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()['code'], 'phone_taken')
        self.assertFalse(self.session()['authenticated'])
        self.account.refresh_from_db()
        self.assertIsNone(self.account.google_sub)

    def test_email_on_several_accounts_is_settled_by_the_phone(self):
        twin = CustomerAccount(phone_number='+254733000000', full_name='Wanjiru Two', email='wanjiru@example.com')
        twin.set_password('pass-12345')
        twin.save()
        location = self.callback(self.customer_start(), id_token(email='wanjiru@example.com', sub='g-w'))
        self.assertIn('google=finish', location)
        done = self.finish(phone_number='0733 000 000')
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()['account']['id'], twin.id)

    def test_finish_without_google_is_refused(self):
        refused = self.finish(phone_number='0722 000 111')
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()['code'], 'google_expired')
        self.assertFalse(CustomerAccount.objects.filter(phone_number='+254722000111').exists())

    def test_errors_go_back_to_the_booking_page(self):
        location = self.callback(self.customer_start(), id_token(email_verified=False))
        self.assertEqual(location, f'https://getvelora.co.ke/book/{self.business.slug}?google_error=unverified')

    def test_inactive_customer_stays_out(self):
        self.account.is_active = False
        self.account.google_sub = 'g-w'
        self.account.save()
        location = self.callback(self.customer_start(), id_token(email='wanjiru@example.com', sub='g-w'))
        self.assertIn('google_error=inactive', location)
        self.assertFalse(self.session()['authenticated'])
