import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from bookings.tests import VeloraTestCase
from customers.models import CustomerAccount

from . import password_reset

User = get_user_model()
LINK = re.compile(r'(?P<path>/[\w/-]*reset-password)\?uid=(?P<uid>[\w-]+)&token=(?P<token>[\w-]+)')


@override_settings(VELORA_RESET_EMAIL_ASYNC=False, FRONTEND_URL='https://getvelora.co.ke')
class ResetTestCase(VeloraTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.provider = mock.Mock()
        patcher = mock.patch('notifications.providers.get_provider', return_value=self.provider)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.web = APIClient(enforce_csrf_checks=True)
        self.csrf = self.web.get('/cu/session/').json()['csrfToken']

    def post(self, url, data):
        return self.web.post(url, data, format='json', HTTP_X_CSRFTOKEN=self.csrf)

    def sent(self):
        return [c.kwargs for c in self.provider.send_email.call_args_list]

    def link_from(self, email):
        match = LINK.search(email['text'])
        self.assertIsNotNone(match, email['text'])
        self.assertIn(match.group(0).replace('&', '&amp;'), email['html'])
        return match


class OwnerPasswordResetTests(ResetTestCase):
    def test_unknown_and_known_email_get_the_same_answer(self):
        unknown = self.post('/idn/api/auth/password-reset/', {'email': 'nobody@example.com'})
        known = self.post('/idn/api/auth/password-reset/', {'email': 'Owner@Example.com'})
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(unknown.json(), known.json())
        self.assertEqual(len(self.sent()), 1)
        email = self.sent()[0]
        self.assertEqual(email['to'], 'owner@example.com')
        self.assertEqual(email['subject'], 'Reset your Velora password')
        self.assertIn('Genmars Tech', email['html'])
        self.assertIn('Choose a new password', email['html'])
        self.assertIn('https://getvelora.co.ke/reset-password?uid=', email['text'])

    def test_link_resets_password_logs_in_and_works_once(self):
        self.post('/idn/api/auth/password-reset/', {'email': 'owner@example.com'})
        link = self.link_from(self.sent()[0])
        payload = {'uid': link['uid'], 'token': link['token']}

        self.assertEqual(self.post('/idn/api/auth/password-reset/validate/', payload).json()['valid'], True)
        weak = self.post('/idn/api/auth/password-reset/confirm/', {**payload, 'password': '123'})
        self.assertEqual(weak.status_code, 400)
        self.assertIn('password', weak.json())

        done = self.post('/idn/api/auth/password-reset/confirm/', {**payload, 'password': 'New-Velora-pass-9'})
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json()['authenticated'])
        self.csrf = done.json()['csrfToken']
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password('New-Velora-pass-9'))
        me = self.web.get('/idn/api/auth/me/').json()
        self.assertTrue(me['authenticated'])

        again = self.post('/idn/api/auth/password-reset/confirm/', {**payload, 'password': 'Another-pass-77'})
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json()['code'], 'invalid_link')
        self.assertEqual(self.post('/idn/api/auth/password-reset/validate/', payload).status_code, 400)

    def test_reset_signs_out_other_sessions(self):
        other = APIClient()
        self.assertEqual(other.post('/idn/api/auth/login/', {'email': 'owner@example.com', 'password': 'pass-12345'},
                                    format='json').status_code, 200)
        self.post('/idn/api/auth/password-reset/', {'email': 'owner@example.com'})
        link = self.link_from(self.sent()[0])
        self.post('/idn/api/auth/password-reset/confirm/',
                  {'uid': link['uid'], 'token': link['token'], 'password': 'New-Velora-pass-9'})
        self.assertFalse(other.get('/idn/api/auth/me/').json()['authenticated'])

    def test_link_expires(self):
        self.post('/idn/api/auth/password-reset/', {'email': 'owner@example.com'})
        link = self.link_from(self.sent()[0])
        with mock.patch.object(default_token_generator, '_now',
                               return_value=default_token_generator._now() + timedelta(hours=2)):
            response = self.post('/idn/api/auth/password-reset/validate/',
                                 {'uid': link['uid'], 'token': link['token']})
        self.assertEqual(response.status_code, 400)

    def test_garbage_links_are_rejected(self):
        for uid, token in [('', ''), ('abc', 'def'), ('MQ', 'x-y'), ('!!', '??')]:
            response = self.post('/idn/api/auth/password-reset/confirm/',
                                 {'uid': uid or 'x', 'token': token or 'x', 'password': 'New-Velora-pass-9'})
            self.assertEqual(response.status_code, 400, (uid, token))

    def test_inactive_owner_gets_no_email(self):
        self.owner.is_active = False
        self.owner.save()
        self.post('/idn/api/auth/password-reset/', {'email': 'owner@example.com'})
        self.assertEqual(self.sent(), [])

    def test_emails_per_account_are_capped(self):
        for _ in range(5):
            self.post('/idn/api/auth/password-reset/', {'email': 'owner@example.com'})
        self.assertEqual(len(self.sent()), password_reset.RESET_EMAILS_PER_HOUR)


class CustomerPasswordResetTests(ResetTestCase):
    def setUp(self):
        super().setUp()
        self.account = CustomerAccount(phone_number='+254722000111', full_name='Mary Wanjiku',
                                       email='mary@example.com')
        self.account.set_password('Velora-pass-1')
        self.account.save()

    def test_request_by_phone_or_email_same_answer_for_strangers(self):
        by_phone = self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0722 000 111'})
        by_email = self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': 'MARY@example.com'})
        stranger = self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0799 999 999'})
        self.assertEqual(by_phone.json(), stranger.json())
        self.assertEqual(by_email.status_code, 200)
        self.assertEqual(len(self.sent()), 2)
        email = self.sent()[0]
        self.assertEqual(email['to'], 'mary@example.com')
        self.assertEqual(email['subject'], 'Reset your password · Glow Salon')
        self.assertEqual(email['reply_to'], 'glow@example.com')
        self.assertIn('ending 111', email['text'])
        self.assertEqual(self.link_from(email).group('path'), '/book/glow-salon/reset-password')

    def test_account_without_email_gets_nothing(self):
        self.account.email = ''
        self.account.save()
        self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0722000111'})
        self.assertEqual(self.sent(), [])

    def test_reset_signs_in_joins_and_logs_out_other_browsers(self):
        other = APIClient(enforce_csrf_checks=True)
        other_csrf = other.get('/cu/session/').json()['csrfToken']
        other.post('/cu/login/', {'phone_number': '0722000111', 'password': 'Velora-pass-1'},
                   format='json', HTTP_X_CSRFTOKEN=other_csrf)
        self.assertTrue(other.get('/cu/session/').json()['authenticated'])

        self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0722000111'})
        link = self.link_from(self.sent()[0])
        payload = {'uid': link['uid'], 'token': link['token']}
        self.assertEqual(self.post('/cu/password-reset/validate/', payload).json()['first_name'], 'Mary')
        done = self.post('/cu/password-reset/confirm/',
                         {**payload, 'business': 'glow-salon', 'password': 'Fresh-pass-2026'})
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json()['authenticated'])
        self.assertTrue(done.json()['joined'])
        self.account.refresh_from_db()
        self.assertTrue(self.account.check_password('Fresh-pass-2026'))
        self.assertFalse(other.get('/cu/session/').json()['authenticated'])

        again = self.post('/cu/password-reset/confirm/', {**payload, 'password': 'Other-pass-2026'})
        self.assertEqual(again.status_code, 400)

    def test_owner_and_customer_tokens_do_not_mix(self):
        # A customer id that happens to equal an owner id: the owner endpoint must not accept a customer token.
        self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0722000111'})
        link = self.link_from(self.sent()[0])
        response = self.post('/idn/api/auth/password-reset/validate/', {'uid': link['uid'], 'token': link['token']})
        self.assertEqual(response.status_code, 400)

    def test_signing_in_invalidates_an_unused_link(self):
        self.post('/cu/password-reset/', {'business': 'glow-salon', 'identifier': '0722000111'})
        link = self.link_from(self.sent()[0])
        self.post('/cu/login/', {'phone_number': '0722000111', 'password': 'Velora-pass-1'})
        response = self.post('/cu/password-reset/validate/', {'uid': link['uid'], 'token': link['token']})
        self.assertEqual(response.status_code, 400)


class OnboardingProgressTests(TestCase):
    """Closing the tab during "Set up your business" comes back to the same step."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        self.owner = get_user_model().objects.create_user('new@example.com', 'pass-12345', full_name='New Owner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def create_business(self):
        import uuid
        return self.client.post('/bn/business/', {
            'business_name': 'Glow Salon', 'business_description': 'Hair', 'business_category': 'SC',
            'whatsapp_number': '+254700000000', 'business_email': 'glow@example.com',
            'creation_request_id': str(uuid.uuid4()),
        }, format='multipart')

    def test_nothing_started(self):
        data = self.client.get('/idn/api/onboarding/').json()
        self.assertFalse(data['active'])
        self.assertEqual(data['step'], 1)

    def test_step_one_draft_comes_back(self):
        draft = {'business': {'business_name': 'Glow', 'business_category': 'SC'}}
        response = self.client.put('/idn/api/onboarding/', {'step': 1, 'draft': draft}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        data = self.client.get('/idn/api/onboarding/').json()
        self.assertTrue(data['active'])
        self.assertEqual(data['draft'], draft)

    def test_creating_the_business_moves_to_services(self):
        self.client.put('/idn/api/onboarding/', {'step': 1, 'draft': {'business': {'business_name': 'Glow'}}}, format='json')
        created = self.create_business()
        self.assertEqual(created.status_code, 201, created.content)
        data = self.client.get('/idn/api/onboarding/').json()
        self.assertTrue(data['active'])
        self.assertEqual(data['step'], 2)
        self.assertEqual(data['business']['id'], created.json()['id'])
        self.assertNotIn('business', data['draft'])

    def test_later_steps_and_finish(self):
        business_id = self.create_business().json()['id']
        response = self.client.put('/idn/api/onboarding/', {
            'step': 3, 'business': business_id, 'draft': {'staff': {'staff_name': 'Amina'}, 'junk': {'x': 1}},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['draft'], {'staff': {'staff_name': 'Amina'}})
        self.assertEqual(self.client.get('/idn/api/onboarding/').json()['step'], 3)
        self.client.post('/idn/api/onboarding/finish/')
        self.assertFalse(self.client.get('/idn/api/onboarding/').json()['active'])

    def test_cannot_point_at_someone_elses_business(self):
        from django.contrib.auth import get_user_model
        from business.models import Business
        other = get_user_model().objects.create_user('other@example.com', 'pass-12345', full_name='Other')
        theirs = Business.objects.create(
            business_owner=other, business_name='Theirs', business_description='x',
            whatsapp_number='+254700000001', business_email='t@example.com',
        )
        response = self.client.put('/idn/api/onboarding/', {'step': 2, 'business': theirs.id}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_step_two_needs_a_business(self):
        response = self.client.put('/idn/api/onboarding/', {'step': 2}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_start_over(self):
        self.client.put('/idn/api/onboarding/', {'step': 1, 'draft': {'business': {'business_name': 'Glow'}}}, format='json')
        self.assertEqual(self.client.delete('/idn/api/onboarding/').status_code, 204)
        self.assertFalse(self.client.get('/idn/api/onboarding/').json()['active'])
