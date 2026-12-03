import re
from datetime import datetime, timezone as dt_timezone
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from business.models import Business

from . import catalog, services
from .models import OwnerReleaseState, ReleaseEmail

User = get_user_model()


def joined(user, year, month, day):
    User.objects.filter(pk=user.pk).update(date_joined=datetime(year, month, day, 9, tzinfo=dt_timezone.utc))
    user.refresh_from_db()
    return user


class CatalogTests(TestCase):
    def test_versions_are_semver_newest_first_and_unique(self):
        parts = [r.parts for r in catalog.RELEASES]
        self.assertEqual(parts, sorted(parts, reverse=True))
        self.assertEqual(len(parts), len(set(parts)))
        self.assertEqual(catalog.VERSION, catalog.RELEASES[0].version)

    def test_kind_follows_the_version(self):
        self.assertEqual(catalog.get_release('3.0.0').kind, catalog.MAJOR)
        self.assertEqual(catalog.get_release('2.0.0').kind, catalog.MAJOR)
        self.assertEqual(catalog.get_release('1.1.0').kind, catalog.MINOR)
        self.assertIsNone(catalog.get_release('nonsense'))
        self.assertEqual(catalog.get_release('v1.1.0').version, '1.1.0')

    def test_changelog_lists_every_release(self):
        changelog = (Path(__file__).resolve().parent.parent / 'CHANGELOG.md').read_text()
        listed = re.findall(r'^## \[?(\d+\.\d+\.\d+)', changelog, flags=re.M)
        self.assertEqual(listed, [r.version for r in catalog.RELEASES])


class WhatsNewApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Wanjiru Kamau')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_public_list(self):
        res = APIClient().get('/releases/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['version'], catalog.VERSION)
        self.assertEqual(res.data['releases'][0]['version'], catalog.VERSION)
        self.assertIn('highlights', res.data['releases'][0])

    def test_existing_owner_sees_the_major_release_once(self):
        joined(self.owner, 2026, 11, 27)
        res = self.client.get('/releases/whats-new/')
        self.assertEqual([r['version'] for r in res.data['releases']], ['4.0.0', '3.0.0', '2.0.0'])

        res = self.client.post('/releases/whats-new/', {'version': '4.0.0'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.get('/releases/whats-new/').data['releases'], [])

    def test_minor_releases_are_not_announced(self):
        joined(self.owner, 2026, 11, 28)  # after 1.0.0, before 1.1.0
        versions = [r['version'] for r in self.client.get('/releases/whats-new/').data['releases']]
        self.assertNotIn('1.1.0', versions)
        self.assertNotIn('1.0.0', versions)

    def test_owner_who_joined_after_the_release_is_not_told_it_is_new(self):
        joined(self.owner, 2026, 12, 5)
        self.assertEqual(self.client.get('/releases/whats-new/').data['releases'], [])

    def test_seen_never_moves_backwards(self):
        services.mark_seen(self.owner, '3.0.0')
        self.client.post('/releases/whats-new/', {'version': '1.0.0'}, format='json')
        self.assertEqual(OwnerReleaseState.objects.get(owner=self.owner).seen_version, '3.0.0')

    def test_unknown_version_is_refused(self):
        res = self.client.post('/releases/whats-new/', {'version': '9.9.9'}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_needs_sign_in(self):
        self.assertEqual(APIClient().get('/releases/whats-new/').status_code, 403)

    def test_new_owner_gets_the_welcome_tour_once(self):
        joined(self.owner, 2026, 12, 5)
        self.assertIs(self.client.get('/releases/whats-new/').data['welcome'], True)

        res = self.client.post('/releases/whats-new/', {'welcomed': True}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['seen_version'], catalog.VERSION)
        self.assertIs(self.client.get('/releases/whats-new/').data['welcome'], False)

    def test_the_tour_counts_as_reading_the_release_notes(self):
        joined(self.owner, 2026, 11, 27)
        services.mark_welcomed(self.owner)
        self.assertEqual(self.client.get('/releases/whats-new/').data['releases'], [])


class EmailPreferencesTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Wanjiru')
        self.token = services.unsubscribe_token(self.owner)
        self.url = f'/releases/email-preferences/{self.token}/'

    def test_turn_off_and_back_on(self):
        client = APIClient(enforce_csrf_checks=True)
        self.assertTrue(client.get(self.url).data['subscribed'])
        self.assertFalse(client.post(self.url, {'subscribed': False}, format='json').data['subscribed'])
        self.assertFalse(OwnerReleaseState.objects.get(owner=self.owner).product_emails)
        self.assertTrue(client.post(self.url, {'subscribed': True}, format='json').data['subscribed'])

    def test_one_click_post_with_no_body_unsubscribes(self):
        res = APIClient(enforce_csrf_checks=True).post(
            self.url, 'List-Unsubscribe=One-Click', content_type='application/x-www-form-urlencoded')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.data['subscribed'])

    def test_tampered_token(self):
        self.assertEqual(APIClient().get(f'/releases/email-preferences/{self.token}x/').status_code, 404)


@override_settings(VELORA_NOTIFICATION_PROVIDERS={'email': 'console'}, FRONTEND_URL='https://getvelora.co.ke',
                   VELORA_API_URL='https://api.getvelora.co.ke')
class AnnounceCommandTests(TestCase):
    def setUp(self):
        self.a = User.objects.create_user('a@example.com', 'pass-12345', full_name='Akinyi Otieno')
        self.b = User.objects.create_user('b@example.com', 'pass-12345', full_name='Baraka')
        self.no_business = User.objects.create_user('c@example.com', 'pass-12345', full_name='Chebet')
        for i, owner in enumerate([self.a, self.b]):
            Business.objects.create(business_owner=owner, business_name=f'Glow {i}', business_category='salon')
        services.set_product_emails(self.b, False)

    def run_command(self, *args):
        out = StringIO()
        call_command('announce_release', *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def test_dry_run_sends_nothing(self):
        with mock.patch('notifications.providers.ConsoleProvider.send_email') as send:
            out = self.run_command()
        send.assert_not_called()
        self.assertIn('1 owner(s)', out)
        self.assertIn('a@example.com', out)

    def test_send_once_to_subscribed_owners(self):
        with mock.patch('notifications.providers.ConsoleProvider.send_email', return_value='id-1') as send:
            self.run_command('--send', '--pause', '0')
            self.run_command('--send', '--pause', '0')
        self.assertEqual(send.call_count, 1)
        kwargs = send.call_args.kwargs
        self.assertEqual(kwargs['to'], 'a@example.com')
        self.assertIn('4.0.0', kwargs['subject'])
        self.assertIn('Hi Akinyi', kwargs['html'])
        self.assertIn('https://getvelora.co.ke/email-preferences?token=', kwargs['text'])
        self.assertTrue(kwargs['headers']['List-Unsubscribe'].startswith('<https://api.getvelora.co.ke/releases/'))
        self.assertEqual(ReleaseEmail.objects.get().owner, self.a)

    def test_test_send_records_nothing(self):
        with mock.patch('notifications.providers.ConsoleProvider.send_email', return_value='id') as send:
            self.run_command('--test', 'me@example.com')
        self.assertEqual(send.call_args.kwargs['to'], 'me@example.com')
        self.assertFalse(ReleaseEmail.objects.exists())

    def test_minor_release_needs_force(self):
        with self.assertRaises(CommandError):
            self.run_command('--release', '1.1.0')
