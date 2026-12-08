import logging

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from business.models import Business

from .flags import red_flags
from .models import ActivityLog, ErrorEvent, SupportTicket

User = get_user_model()


@override_settings(VELORA_PAYWALL_ENABLED=False)
class OpsTestCase(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('team@velora.test', 'pass-12345', full_name='Team Member', is_staff=True)
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Wanjiku Owner')
        self.business = Business.objects.create(
            business_owner=self.owner, business_name='Glow Salon', business_description='Hair',
            whatsapp_number='+254700000000', business_email='glow@example.com',
        )
        self.client = APIClient()

    def as_staff(self):
        self.client.force_authenticate(self.staff)

    def as_owner(self):
        self.client.force_authenticate(self.owner)


class AccessTests(OpsTestCase):
    def test_owners_and_guests_cannot_open_admin_apis(self):
        for name in ('ops-overview', 'ops-errors', 'ops-activity', 'ops-businesses', 'ops-users', 'ops-tickets',
                     'ops-payments', 'ops-notifications', 'ops-invites', 'ops-flags', 'ops-stats'):
            self.client.force_authenticate(None)
            self.assertIn(self.client.get(reverse(name)).status_code, (401, 403), name)
            self.as_owner()
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_staff_can_open_everything(self):
        self.as_staff()
        for name in ('ops-overview', 'ops-errors', 'ops-activity', 'ops-businesses', 'ops-users', 'ops-tickets',
                     'ops-payments', 'ops-notifications', 'ops-invites', 'ops-flags', 'ops-stats'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse('ops-business', args=[self.business.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('ops-user', args=[self.owner.pk])).status_code, 200)


class ErrorCaptureTests(OpsTestCase):
    def test_browser_reports_group_by_fingerprint(self):
        for n in (1, 2):
            r = self.client.post(reverse('ops-error-report'), {
                'kind': 'error', 'name': 'TypeError', 'message': f"Cannot read properties of undefined (reading 'id') {n}",
                'stack': 'TypeError: x\n    at BookingPage (app.js:10:4)', 'url': 'https://getvelora.co.ke/book/glow',
                'route': '/book/:businessRef', 'release': '4.1.0'}, format='json')
            self.assertEqual(r.status_code, 204)
        self.assertEqual(ErrorEvent.objects.count(), 1)
        e = ErrorEvent.objects.get()
        self.assertEqual((e.source, e.count), ('frontend', 2))
        self.assertEqual(e.occurrences.count(), 2)

    def test_logged_server_errors_are_saved_and_reopen_when_back(self):
        log = logging.getLogger('velora.notifications')
        try:
            raise RuntimeError('provider exploded')
        except RuntimeError:
            log.exception('Sending failed')
        e = ErrorEvent.objects.get()
        self.assertEqual(e.source, 'job')
        self.assertIn('RuntimeError', e.title)
        e.status = 'resolved'
        e.save()
        try:
            raise RuntimeError('provider exploded')
        except RuntimeError:
            log.exception('Sending failed')
        e.refresh_from_db()
        self.assertEqual((e.status, e.regressed, e.count), ('open', True, 2))

    def test_rejected_requests_are_recorded(self):
        self.client.get('/bk/public/no-such-business/')
        e = ErrorEvent.objects.get(source='api')
        self.assertIn('404', e.title)

    def test_staff_can_resolve(self):
        self.client.post(reverse('ops-error-report'), {'message': 'Boom', 'name': 'Error'}, format='json')
        e = ErrorEvent.objects.get()
        self.as_staff()
        r = self.client.patch(reverse('ops-error', args=[e.pk]), {'status': 'resolved', 'note': 'Fixed in 4.1'},
                              format='json')
        self.assertEqual(r.status_code, 200)
        e.refresh_from_db()
        self.assertEqual((e.status, e.resolved_by), ('resolved', self.staff))


class ActivityTests(OpsTestCase):
    def test_model_changes_are_logged_with_diff(self):
        self.business.business_name = 'Glow Studio'
        self.business.save()
        row = ActivityLog.objects.filter(action='business.business.updated').get()
        self.assertEqual(row.changes['business_name'], ['Glow Salon', 'Glow Studio'])
        self.assertEqual(row.business, self.business)
        self.assertTrue(ActivityLog.objects.filter(action='business.business.created').exists())

    def test_failed_login_is_logged(self):
        c = APIClient()
        c.post('/idn/api/auth/login/', {'email': 'owner@example.com', 'password': 'wrong'}, format='json')
        row = ActivityLog.objects.get(action='auth.login_failed')
        self.assertEqual((row.actor_label, row.level), ('owner@example.com', 'warning'))
        c.post('/idn/api/auth/login/', {'email': 'owner@example.com', 'password': 'pass-12345'}, format='json')
        self.assertTrue(ActivityLog.objects.filter(action='auth.login', actor=self.owner).exists())

    def test_passwords_are_never_logged(self):
        self.owner.set_password('another-secret-1')
        self.owner.save()
        for row in ActivityLog.objects.all():
            self.assertNotIn('password', row.changes)

    def test_activity_filters(self):
        self.as_staff()
        r = self.client.get(reverse('ops-activity'), {'business': self.business.pk})
        self.assertTrue(r.data['count'] >= 1)


class RedFlagTests(OpsTestCase):
    def test_failed_logins_raise_a_flag(self):
        c = APIClient()
        for _ in range(5):
            c.post('/idn/api/auth/login/', {'email': 'owner@example.com', 'password': 'nope'}, format='json')
        keys = [f['key'] for f in red_flags()]
        self.assertIn('security.failed_logins', keys)


class ManageTests(OpsTestCase):
    def test_pause_booking_page(self):
        self.as_staff()
        url = reverse('ops-business-suspend', args=[self.business.pk])
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 400)  # needs a reason
        self.assertEqual(self.client.post(url, {'reason': 'Fake business'}, format='json').status_code, 200)
        r = APIClient().get(f'/bk/public/{self.business.slug}/')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.data['code'], 'paused')
        self.client.post(url, {'suspend': False}, format='json')
        self.assertNotEqual(APIClient().get(f'/bk/public/{self.business.slug}/').status_code, 404)
        self.assertTrue(ActivityLog.objects.filter(action='admin.business_paused').exists())

    def test_deactivate_and_early_access(self):
        self.as_staff()
        url = reverse('ops-user-action', args=[self.owner.pk])
        r = self.client.post(url, {'action': 'deactivate', 'reason': 'Spam'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.is_active)
        self.client.post(url, {'action': 'activate'}, format='json')
        r = self.client.post(url, {'action': 'grant_early_access', 'until': '2030-01-31'}, format='json')
        self.assertTrue(r.data['early_access'])
        # Only superusers can add team members.
        self.assertEqual(self.client.post(url, {'action': 'make_staff'}, format='json').status_code, 403)
        # Nobody can lock themselves out.
        self.assertEqual(self.client.post(reverse('ops-user-action', args=[self.staff.pk]),
                                          {'action': 'deactivate', 'reason': 'x'}, format='json').status_code, 400)


class SupportTicketTests(OpsTestCase):
    def test_full_ticket_conversation(self):
        self.as_owner()
        r = self.client.post(reverse('ops-support-tickets'), {
            'category': 'payments', 'subject': 'M-Pesa prompt not arriving',
            'body': 'I pressed pay and nothing came to my phone.', 'business': self.business.pk,
            'context': {'page': '/dashboard/glow-salon/plan'}}, format='json')
        self.assertEqual(r.status_code, 201)
        tid = r.data['id']
        self.assertEqual(r.data['priority'], 'high')

        # The team sees it, replies, and leaves a private note.
        self.as_staff()
        r = self.client.get(reverse('ops-tickets'))
        self.assertEqual(r.data['count'], 1)
        self.assertTrue(r.data['results'][0]['unread'])
        self.client.post(reverse('ops-ticket-messages', args=[tid]), {'body': 'Checking now', 'internal': True},
                         format='json')
        r = self.client.post(reverse('ops-ticket-messages', args=[tid]), {'body': 'Please try again now.'},
                             format='json')
        self.assertEqual(r.data['status'], 'waiting')
        self.assertEqual(r.data['assigned_to']['id'], self.staff.pk)

        # The owner sees the reply but not the note, and has one unread.
        self.as_owner()
        self.assertEqual(self.client.get(reverse('ops-support-unread')).data['unread'], 1)
        r = self.client.get(reverse('ops-support-ticket', args=[tid]))
        bodies = [m['body'] for m in r.data['thread']]
        self.assertEqual(bodies, ['I pressed pay and nothing came to my phone.', 'Please try again now.'])
        self.assertEqual(self.client.get(reverse('ops-support-unread')).data['unread'], 0)
        r = self.client.post(reverse('ops-support-ticket', args=[tid]), {'status': 'resolved'}, format='json')
        self.assertEqual(r.data['status'], 'resolved')

    def test_owners_only_see_their_own(self):
        other = User.objects.create_user('other@example.com', 'pass-12345', full_name='Other')
        t = SupportTicket.objects.create(owner=other, category='bug', subject='Mine')
        self.as_owner()
        self.assertEqual(self.client.get(reverse('ops-support-ticket', args=[t.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('ops-support-tickets')).data['results'], [])

    def test_validation(self):
        self.as_owner()
        r = self.client.post(reverse('ops-support-tickets'), {'category': 'nope', 'subject': '', 'body': ''},
                             format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.data), {'category', 'subject', 'body'})
