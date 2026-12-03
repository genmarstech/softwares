import logging
from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import Business, BusinessStaff, Service
from notifications.models import Notification

from . import services
from .models import Booking, BookingEvent, Customer, Payment, TimeOff, WaitlistEntry, WorkingHours

User = get_user_model()
NAIROBI = ZoneInfo('Africa/Nairobi')


def next_weekday(weekday, weeks_ahead=1):
    today = timezone.now().astimezone(NAIROBI).date()
    days = (weekday - today.weekday()) % 7 or 7
    return today + timedelta(days=days + 7 * (weeks_ahead - 1))


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=NAIROBI)


class VeloraTestCase(TestCase):
    def setUp(self):
        logging.disable(logging.INFO)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Owner One')
        self.other = User.objects.create_user('other@example.com', 'pass-12345', full_name='Owner Two')
        self.business = Business.objects.create(
            business_owner=self.owner, business_name='Glow Salon', business_description='Hair',
            whatsapp_number='+254700000000', business_email='glow@example.com',
        )
        self.other_business = Business.objects.create(
            business_owner=self.other, business_name='Other Spa', business_description='Spa',
            business_category='SP', whatsapp_number='+254700000001', business_email='spa@example.com',
        )
        services.ensure_business_defaults(self.business)
        services.ensure_business_defaults(self.other_business)
        self.policy = services.get_policy(self.business)
        self.policy.min_notice_minutes = 0
        self.policy.hours_confirmed = True
        self.policy.save()
        self.service = Service.objects.create(
            business=self.business, service_name='Haircut', price=Decimal('1000'), duration_minutes=60,
        )
        self.staff = BusinessStaff.objects.create(
            business=self.business, staff_name='Amina', staff_email='amina@example.com', id_number='1234',
        )
        self.customer = Customer.objects.create(
            business=self.business, full_name='Jane Doe', email='jane@example.com', phone_number='+254711111111',
        )
        self.monday = next_weekday(0)
        self.client = APIClient()

    def login(self, user=None):
        self.client.force_authenticate(user or self.owner)

    def book(self, start, **kwargs):
        params = dict(business=self.business, service=self.service, customer=self.customer, start=start,
                      staff=self.staff)
        params.update(kwargs)
        with self.captureOnCommitCallbacks(execute=True):
            return services.create_booking(**params)


class TenantIsolationTests(VeloraTestCase):
    def test_services_list_is_scoped_to_the_owners_business(self):
        Service.objects.create(business=self.other_business, service_name='Massage', price=10, duration_minutes=30)
        self.login()
        response = self.client.get('/bn/services/', {'business': self.business.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s['service_name'] for s in response.json()], ['Haircut'])

    def test_cannot_read_another_owners_business_data(self):
        self.login(self.other)
        for url in ('/bn/services/', '/bn/staff/', '/bk/bookings/', '/bk/customers/', '/bk/policy/'):
            response = self.client.get(url, {'business': self.business.id})
            self.assertEqual(response.status_code, 404, url)

    def test_cannot_open_another_owners_booking_by_id(self):
        booking = self.book(at(self.monday, 10))
        self.login(self.other)
        self.assertEqual(self.client.get(f'/bk/bookings/{booking.id}/').status_code, 404)
        self.assertEqual(self.client.post(f'/bk/bookings/{booking.id}/cancel/').status_code, 404)

    def test_cannot_create_service_for_another_business(self):
        self.login(self.other)
        response = self.client.post('/bn/services/', {
            'business': self.business.id, 'service_name': 'Sneaky', 'price': '1', 'duration_minutes': 30,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('business', response.json())

    def test_every_business_scoped_api_rejects_another_owners_business(self):
        """Swapping in another owner's business id (e.g. by editing the dashboard URL)
        must never return or change their data, on any endpoint."""
        from .models import Location, Resource
        location = Location.objects.create(business=self.business, name='Main')
        resource = Resource.objects.create(business=self.business, name='Chair 1')
        booking = self.book(at(self.monday, 10))
        hours = WorkingHours.objects.filter(business=self.business).first()
        time_off = TimeOff.objects.create(business=self.business, start=at(self.monday, 8), end=at(self.monday, 9))
        waitlist = WaitlistEntry.objects.create(business=self.business, customer=self.customer, service=self.service,
                                                desired_date=self.monday)
        notification = Notification.objects.create(business=self.business, booking=booking, event='booking_confirmed', channel='email',
                                                   recipient_type='customer', to_address='jane@example.com')
        self.login(self.other)

        # Reads that name the victim's business.
        reads = ['/bn/services/', '/bn/staff/', '/bk/bookings/', '/bk/customers/', '/bk/policy/',
                 '/bk/working-hours/', '/bk/time-off/', '/bk/locations/', '/bk/resources/', '/bk/waitlist/',
                 '/bk/notifications/', '/bk/analytics/', '/bk/analytics/export/', '/bk/overview/',
                 '/bk/overview/performance/', '/bk/payments/', '/bots/settings/']
        for url in reads:
            self.assertEqual(self.client.get(url, {'business': self.business.id}).status_code, 404, url)
        self.assertEqual(self.client.get('/bk/availability/', {
            'business': self.business.id, 'service': self.service.id, 'date': self.monday.isoformat(),
        }).status_code, 404)
        self.assertEqual(self.client.patch(f'/bk/policy/?business={self.business.id}', {'deposit_percent': 0},
                                           format='json').status_code, 404)
        self.assertEqual(self.client.patch('/bots/settings/', {'business': self.business.id, 'telegram_enabled': False},
                                           format='json').status_code, 404)

        # The business itself.
        url = f'/bn/business/{self.business.id}/'
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {'business_name': 'Hacked'}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertNotIn(self.business.id, [b['id'] for b in self.client.get('/bn/business/').json()])

        # Records of the victim's business, opened, changed or deleted by id.
        records = {
            '/bn/services/': self.service, '/bn/staff/': self.staff, '/bk/customers/': self.customer,
            '/bk/working-hours/': hours, '/bk/time-off/': time_off, '/bk/locations/': location,
            '/bk/resources/': resource, '/bk/waitlist/': waitlist, '/bk/bookings/': booking,
        }
        for base, obj in records.items():
            detail = f'{base}{obj.pk}/'
            # 405: that route has no such action at all (e.g. waitlist has no detail view).
            self.assertIn(self.client.get(detail).status_code, (404, 405), detail)
            self.assertIn(self.client.patch(detail, {}, format='json').status_code, (404, 405), detail)
            self.assertIn(self.client.delete(detail).status_code, (404, 405), detail)
        self.assertEqual(self.client.get(f'/bk/notifications/{notification.pk}/').status_code, 404)
        self.assertEqual(self.client.post(f'/bk/notifications/{notification.pk}/retry/').status_code, 404)
        actions = {'confirm': {}, 'cancel': {}, 'complete': {}, 'no-show': {}, 'check-in': {},
                   'payments': {'amount': '100', 'kind': 'deposit'},
                   'reschedule': {'start': at(self.monday, 12).isoformat()}}
        for action, payload in actions.items():
            response = self.client.post(f'/bk/bookings/{booking.pk}/{action}/', payload, format='json')
            self.assertEqual(response.status_code, 404, (action, response.content))
        self.assertEqual(self.client.get(f'/bk/customers/{self.customer.pk}/bookings/').status_code, 404)

        # Writes into the attacker's own business that point at the victim's records.
        own = self.other_business
        bad_writes = [
            ('/bk/bookings/', {'business': own.id, 'service': self.service.id, 'customer_name': 'X',
                               'start': at(self.monday, 11).isoformat()}),
            ('/bn/staff/', {'business': own.id, 'staff_name': 'X', 'staff_email': 'x@example.com',
                            'id_number': '999', 'skills': [self.service.id]}),
            ('/bk/working-hours/', {'business': own.id, 'staff': self.staff.id, 'weekday': 0,
                                    'start_time': '09:00', 'end_time': '17:00'}),
            ('/bk/time-off/', {'business': own.id, 'staff': self.staff.id, 'start': at(self.monday, 8).isoformat(),
                               'end': at(self.monday, 9).isoformat()}),
            ('/bn/services/', {'business': own.id, 'service_name': 'X', 'price': '1', 'duration_minutes': 30,
                               'resource': resource.id}),
            ('/bk/resources/', {'business': own.id, 'name': 'X', 'location': location.id}),
        ]
        for url, payload in bad_writes:
            response = self.client.post(url, payload, format='json')
            self.assertEqual(response.status_code, 400, (url, response.content))
        self.business.refresh_from_db()
        self.assertEqual(self.business.business_name, 'Glow Salon')

    def test_list_requires_business_param(self):
        self.login()
        self.assertEqual(self.client.get('/bk/bookings/').status_code, 400)

    def test_anonymous_cannot_list_services(self):
        self.assertIn(self.client.get('/bn/services/').status_code, (401, 403))


class AuthAndCsrfTests(TestCase):
    def test_csrf_endpoint_sets_cookie_and_session_writes_need_token(self):
        client = APIClient(enforce_csrf_checks=True)
        response = client.post('/idn/api/auth/register/', {
            'full_name': 'New Owner', 'email': 'New@Example.com', 'phone_number': '+254700', 'password': 'Velora!2345',
        }, format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['user']['email'], 'new@example.com')
        self.assertTrue(body['csrfToken'])

        payload = {'business_name': 'X', 'business_description': 'd', 'business_category': 'SC',
                   'whatsapp_number': '+254 712 345 678', 'business_email': 'x@example.com'}
        self.assertEqual(client.post('/bn/business/', payload, format='json').status_code, 403)

        token = client.get('/idn/api/auth/csrf/').json()['csrfToken']
        response = client.post('/bn/business/', payload, format='json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201, response.content)
        # A new business gets default policy and hours.
        business = Business.objects.get(pk=response.json()['id'])
        self.assertTrue(WorkingHours.objects.filter(business=business).exists())

    def test_login_returns_user_and_token(self):
        User.objects.create_user('a@example.com', 'pass-12345', full_name='A')
        response = APIClient().post('/idn/api/auth/login/', {'email': 'A@example.com ', 'password': 'pass-12345'},
                                    format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['user']['name'], 'A')
        self.assertTrue(response.json()['csrfToken'])


class AvailabilityTests(VeloraTestCase):
    def test_slots_follow_working_hours(self):
        slots = services.get_available_slots(self.business, self.service, self.monday)
        self.assertEqual(slots[0]['start'], at(self.monday, 9))
        self.assertEqual(slots[-1]['start'], at(self.monday, 17))

    def test_closed_day_has_no_slots(self):
        self.assertEqual(services.get_available_slots(self.business, self.service, next_weekday(6)), [])

    def test_breaks_bookings_buffers_and_time_off_block_slots(self):
        hours = WorkingHours.objects.get(business=self.business, staff__isnull=True, weekday=0)
        hours.break_start, hours.break_end = time(13), time(14)
        hours.save()
        self.service.buffer_after_minutes = 15
        self.service.save()
        self.book(at(self.monday, 10))
        TimeOff.objects.create(business=self.business, staff=self.staff, start=at(self.monday, 16),
                               end=at(self.monday, 18))
        starts = {s['start'] for s in services.get_available_slots(self.business, self.service, self.monday)}
        self.assertNotIn(at(self.monday, 10), starts)
        self.assertNotIn(at(self.monday, 11), starts)        # 10:00 booking + 15 min cleanup
        self.assertIn(at(self.monday, 11, 15), starts)
        self.assertNotIn(at(self.monday, 12, 30), starts)    # would run into the break
        self.assertIn(at(self.monday, 14), starts)
        self.assertNotIn(at(self.monday, 15, 30), starts)    # time off from 16:00

    def test_staff_skills_limit_who_is_offered(self):
        colour = Service.objects.create(business=self.business, service_name='Colour', price=50, duration_minutes=30)
        self.staff.skills.add(colour)
        self.assertEqual(services.get_available_slots(self.business, self.service, self.monday), [])

    def test_max_advance_window(self):
        self.policy.max_advance_days = 3
        self.policy.save()
        far = timezone.now().astimezone(NAIROBI).date() + timedelta(days=10)
        self.assertEqual(services.get_available_slots(self.business, self.service, far), [])


class BookingEngineTests(VeloraTestCase):
    def test_double_booking_is_prevented(self):
        self.book(at(self.monday, 10))
        with self.assertRaises(services.BookingError) as ctx:
            self.book(at(self.monday, 10, 30))
        self.assertEqual(ctx.exception.code, 'conflict')

    def test_any_staff_picks_a_free_member(self):
        second = BusinessStaff.objects.create(business=self.business, staff_name='Ben', staff_email='b@x.com',
                                              id_number='999')
        self.book(at(self.monday, 10))
        booking = self.book(at(self.monday, 10), staff=None)
        self.assertEqual(booking.staff, second)

    def test_outside_working_hours_rejected(self):
        with self.assertRaises(services.BookingError):
            self.book(at(self.monday, 7))

    def test_lifecycle_is_logged(self):
        self.policy.auto_confirm = True
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        with self.captureOnCommitCallbacks(execute=True):
            services.reschedule_booking(booking, start=at(self.monday, 12), actor_type=BookingEvent.Actor.OWNER)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.RESCHEDULED)
        self.assertEqual(booking.start, at(self.monday, 12))
        with mock.patch('django.utils.timezone.now', return_value=at(self.monday, 13, 5)):
            services.complete_booking(booking)
        actions = list(booking.events.order_by('created_at', 'id').values_list('action', flat=True))
        self.assertEqual(actions, ['created', 'rescheduled', 'completed'])

    def test_deposit_hold_then_payment_confirms(self):
        self.policy.deposit_required = True
        self.policy.deposit_percentage = Decimal('20')
        self.policy.save()
        booking = self.book(at(self.monday, 10), channel=Booking.Channel.ONLINE)
        self.assertEqual(booking.status, Booking.Status.HELD)
        self.assertEqual(booking.deposit_amount, Decimal('200.00'))
        with self.captureOnCommitCallbacks(execute=True):
            services.record_payment(booking, amount=Decimal('200'), kind=Payment.Kind.DEPOSIT)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(booking.balance_due, Decimal('800.00'))

    def test_expired_hold_frees_the_slot(self):
        self.policy.deposit_required = True
        self.policy.deposit_percentage = Decimal('10')
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        Booking.objects.filter(pk=booking.pk).update(hold_expires_at=timezone.now() - timedelta(minutes=1))
        starts = {s['start'] for s in services.get_available_slots(self.business, self.service, self.monday)}
        self.assertIn(at(self.monday, 10), starts)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(services.expire_holds(), 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    def test_no_show_charges_fee(self):
        self.policy.cancellation_fee_percentage = Decimal('50')
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        with mock.patch('django.utils.timezone.now', return_value=at(self.monday, 11)):
            services.mark_no_show(booking)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.NO_SHOW)
        self.assertEqual(booking.cancellation_fee, Decimal('500.00'))

    def test_walk_in_from_dashboard(self):
        self.login()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post('/bk/bookings/', {
            'business': self.business.id, 'service': self.service.id, 'staff': self.staff.id,
                'customer_name': 'Walk In', 'customer_phone': '+254722222222', 'channel': 'walk_in',
                'start': at(self.monday, 9).isoformat(),
            }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['status'], 'confirmed')
        self.assertTrue(Notification.objects.filter(event='staff_walk_in').exists())


class PublicFlowTests(VeloraTestCase):
    def test_customer_books_views_and_cancels(self):
        client = APIClient()
        info = client.get(f'/bk/public/{self.business.id}/').json()
        self.assertEqual(info['services'][0]['service_name'], 'Haircut')
        self.assertNotIn('staff_email', info['staff'][0])

        slots = client.get(f'/bk/public/{self.business.id}/availability/',
                           {'service': self.service.id, 'date': self.monday.isoformat()}).json()['slots']
        with self.captureOnCommitCallbacks(execute=True):
            response = client.post(f'/bk/public/{self.business.id}/bookings/', {
                'service': self.service.id, 'start': slots[0]['start'], 'full_name': 'Sam Client',
                'email': 'sam@example.com', 'phone_number': '+254733333333', 'intake_notes': 'Sensitive scalp',
            }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        token = response.json()['manage_token']

        manage = client.get(f'/bk/public/manage/{token}/').json()
        self.assertTrue(manage['can_cancel'])
        with self.captureOnCommitCallbacks(execute=True):
            cancelled = client.post(f'/bk/public/manage/{token}/cancel/', {'reason': 'Busy'}, format='json')
        self.assertEqual(cancelled.json()['status'], 'cancelled')

    def test_customer_cannot_cancel_inside_window(self):
        soon = timezone.now() + timedelta(hours=3)
        booking = self.book(soon.replace(second=0, microsecond=0), enforce_policy=False,
                            channel=Booking.Channel.WALK_IN)
        response = APIClient().post(f'/bk/public/manage/{booking.manage_token}/cancel/')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'policy')

    def test_public_double_booking_returns_conflict(self):
        self.book(at(self.monday, 10))
        response = APIClient().post(f'/bk/public/{self.business.id}/bookings/', {
            'service': self.service.id, 'staff': self.staff.id, 'start': at(self.monday, 10).isoformat(),
            'full_name': 'Late Comer', 'email': 'late@example.com', 'phone_number': '+254744444444',
        }, format='json')
        self.assertEqual(response.status_code, 409)

    def test_customer_reschedules(self):
        booking = self.book(at(self.monday, 10))
        response = APIClient().post(f'/bk/public/manage/{booking.manage_token}/reschedule/',
                                    {'start': at(self.monday, 15).isoformat()}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['reschedule_count'], 1)

    def test_waitlist_notified_on_cancellation(self):
        booking = self.book(at(self.monday, 10))
        other = Customer.objects.create(business=self.business, full_name='Wait Er', email='wait@example.com')
        WaitlistEntry.objects.create(business=self.business, customer=other, service=self.service,
                                     desired_date=self.monday)
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(booking, actor_type=BookingEvent.Actor.OWNER)
        self.assertTrue(Notification.objects.filter(event='waitlist_opening', to_address='wait@example.com').exists())


class NotificationTests(VeloraTestCase):
    def test_confirmation_staff_alert_and_reminders(self):
        self.policy.auto_confirm = True
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        customer_msgs = Notification.objects.filter(booking=booking, recipient_type='customer')
        self.assertEqual(set(customer_msgs.filter(event='booking_confirmed').values_list('channel', flat=True)),
                         {'email', 'sms'})
        self.assertTrue(customer_msgs.filter(event='booking_confirmed', status='sent').exists())
        reminders = customer_msgs.filter(event='reminder', status='queued')
        self.assertEqual(reminders.count(), 4)  # 24h and 2h, on email and SMS
        self.assertIn(str(booking.manage_token), customer_msgs.first().body)
        self.assertTrue(Notification.objects.filter(booking=booking, to_address='amina@example.com').exists())

    def test_opt_out_is_respected(self):
        self.customer.opt_out_sms = True
        self.customer.save()
        booking = self.book(at(self.monday, 10))
        self.assertFalse(Notification.objects.filter(booking=booking, channel='sms').exists())

    def test_cancel_cancels_reminders(self):
        booking = self.book(at(self.monday, 10))
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(booking, actor_type=BookingEvent.Actor.OWNER)
        self.assertFalse(Notification.objects.filter(booking=booking, event='reminder', status='queued').exists())

    def test_quiet_hours_defer(self):
        self.policy.quiet_hours_start, self.policy.quiet_hours_end = time(21), time(7)
        self.policy.save()
        from notifications.services import apply_quiet_hours
        late = at(self.monday, 22)
        self.assertEqual(apply_quiet_hours(self.business, late), at(self.monday + timedelta(days=1), 7))
        self.assertEqual(apply_quiet_hours(self.business, at(self.monday, 12)), at(self.monday, 12))

    def test_failed_send_is_retried_then_marked_failed(self):
        from notifications import services as notify
        n = notify.queue(business=self.business, event='reminder', channel='email', to_address='x@example.com',
                         body='hi')
        with mock.patch('notifications.providers.ConsoleProvider.send', side_effect=RuntimeError('down')):
            notify.send(n)
            n.refresh_from_db()
            self.assertEqual((n.status, n.attempts), ('queued', 1))
            self.assertIsNotNone(n.next_attempt_at)
            for _ in range(2):
                Notification.objects.filter(pk=n.pk).update(next_attempt_at=None)
                notify.send(n)
        n.refresh_from_db()
        self.assertEqual(n.status, 'failed')

    def test_process_command_runs(self):
        call_command('process_notifications', stdout=open('/dev/null', 'w'))


class BothPartiesEmailTests(VeloraTestCase):
    """Key booking events email the customer and the business straight away."""

    def emails(self, booking, event, recipient_type):
        return Notification.objects.filter(booking=booking, event=event, channel='email',
                                           recipient_type=recipient_type)

    def test_each_key_event_emails_both_parties_immediately(self):
        booking = self.book(at(self.monday, 10))  # pending by default
        self.assertTrue(self.emails(booking, 'booking_created', 'customer').filter(status='sent').exists())
        self.assertTrue(self.emails(booking, 'staff_new_booking', 'business').filter(status='sent').exists())

        with self.captureOnCommitCallbacks(execute=True):
            services.confirm_booking(booking)
        self.assertEqual(self.emails(booking, 'booking_confirmed', 'customer').get().status, 'sent')
        self.assertEqual(self.emails(booking, 'booking_confirmed', 'business').get().to_address, 'glow@example.com')

        with self.captureOnCommitCallbacks(execute=True):
            services.record_payment(booking, amount=Decimal('500'), kind=Payment.Kind.BALANCE)
        self.assertEqual(self.emails(booking, 'payment_receipt', 'customer').get().status, 'sent')
        self.assertIn('Payment recorded: 500', self.emails(booking, 'payment_receipt', 'business').get().body)

        with self.captureOnCommitCallbacks(execute=True):
            services.reschedule_booking(booking, start=at(self.monday, 14), actor_type=BookingEvent.Actor.OWNER)
        self.assertEqual(self.emails(booking, 'booking_rescheduled', 'customer').get().status, 'sent')
        self.assertTrue(self.emails(booking, 'staff_booking_changed', 'business').filter(status='sent').exists())

        with mock.patch('django.utils.timezone.now', return_value=at(self.monday, 18)):
            with self.captureOnCommitCallbacks(execute=True):
                services.mark_no_show(booking)
        self.assertEqual(self.emails(booking, 'booking_no_show', 'customer').get().status, 'sent')
        self.assertEqual(self.emails(booking, 'booking_no_show', 'business').get().status, 'sent')

        # Only reminders are left waiting, and those were cancelled by the no-show.
        self.assertFalse(Notification.objects.filter(booking=booking, status='queued').exists())

    def test_declining_a_pending_booking_says_declined(self):
        booking = self.book(at(self.monday, 10))
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(booking, actor_type=BookingEvent.Actor.OWNER, reason='Fully booked')
        customer = self.emails(booking, 'booking_cancelled', 'customer').get()
        self.assertIn('declined', customer.subject)
        business = self.emails(booking, 'staff_booking_changed', 'business').get()
        self.assertIn('Declined', business.body)
        self.assertIn('Fully booked', business.body)

    def test_customer_cancelling_emails_the_business(self):
        booking = self.book(at(self.monday, 10))
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(booking, actor_type=BookingEvent.Actor.CUSTOMER)
        self.assertEqual(self.emails(booking, 'booking_cancelled', 'customer').get().subject,
                         'Booking cancelled · Glow Salon')
        self.assertIn('Cancelled by customer', self.emails(booking, 'staff_booking_changed', 'business').get().body)

    def test_customer_gets_email_even_when_business_turned_email_off(self):
        self.policy.notification_channels = ['sms']
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        self.assertTrue(self.emails(booking, 'booking_created', 'customer').exists())
        # Reminders still follow the business's channels.
        self.policy.auto_confirm = True
        self.policy.save()
        later = self.book(at(self.monday, 14))
        self.assertFalse(Notification.objects.filter(booking=later, event='reminder', channel='email').exists())

    def test_email_opt_out_still_wins(self):
        self.customer.opt_out_email = True
        self.customer.save()
        booking = self.book(at(self.monday, 10))
        self.assertFalse(self.emails(booking, 'booking_created', 'customer').exists())

    def test_business_inbox_emailed_even_with_team_alerts_off(self):
        self.policy.notify_staff = False
        self.policy.save()
        booking = self.book(at(self.monday, 10))
        self.assertTrue(self.emails(booking, 'staff_new_booking', 'business').exists())
        self.assertFalse(self.emails(booking, 'staff_new_booking', 'staff').exists())

    def test_falls_back_to_owner_email_without_business_email(self):
        Business.objects.filter(pk=self.business.pk).update(business_email='')
        self.business.refresh_from_db()
        booking = self.book(at(self.monday, 10), business=self.business)
        self.assertEqual(self.emails(booking, 'staff_new_booking', 'business').get().to_address, 'owner@example.com')


class AnalyticsTests(VeloraTestCase):
    def test_report_and_exports(self):
        b1 = self.book(at(self.monday, 10))
        b2 = self.book(at(self.monday, 12))
        with mock.patch('django.utils.timezone.now', return_value=at(self.monday, 18)):
            services.complete_booking(b1)
            services.mark_no_show(b2)
        services.record_payment(b1, amount=Decimal('1000'), kind=Payment.Kind.BALANCE, method='mobile_money')
        self.login()
        params = {'business': self.business.id, 'date_from': self.monday.isoformat(),
                  'date_to': self.monday.isoformat()}
        report = self.client.get('/bk/analytics/', params).json()
        self.assertEqual(report['bookings']['total'], 2)
        self.assertEqual(report['attendance']['no_show_rate_pct'], 50.0)
        self.assertEqual(report['revenue']['collected'], '1000.00')
        self.assertEqual(report['revenue']['by_payment_method'][0]['method'], 'Mobile money')
        self.assertGreater(report['capacity']['occupancy_pct'], 0)

        csv_response = self.client.get('/bk/analytics/export/', params)
        self.assertEqual(csv_response['Content-Type'], 'text/csv')
        self.assertIn('Jane Doe', csv_response.content.decode())
        summary = self.client.get('/bk/analytics/export/', {**params, 'kind': 'summary'}).content.decode()
        self.assertIn('no-show rate %', summary)


class BookingLinkSlugTests(VeloraTestCase):
    def make_business(self, name):
        n = Business.objects.count()
        owner = User.objects.create_user(f'slug{n}@example.com', 'pass-12345', full_name='Slug Owner')
        return Business.objects.create(
            business_owner=owner, business_name=name, business_description='x',
            whatsapp_number='+254700000009', business_email='x@example.com',
        )

    def test_slug_comes_from_name_and_is_unique(self):
        self.assertEqual(self.business.slug, 'glow-salon')
        self.assertEqual(self.make_business('Glow Salon').slug, 'glow-salon-2')
        self.assertEqual(self.make_business('Glow  Salon!').slug, 'glow-salon-3')
        self.assertEqual(self.make_business('Book').slug, 'book-studio')
        self.assertEqual(self.make_business('123').slug, '123-studio')

    def test_backfill_gives_existing_businesses_unique_slugs(self):
        from importlib import import_module
        from django.apps import apps
        Business.objects.filter(pk=self.other_business.pk).update(slug='')
        self.make_business('Other Spa')  # created after, so it already holds other-spa
        migration = import_module('business.migrations.0007_business_slug')
        migration.backfill_slugs(apps, None)
        slugs = list(Business.objects.values_list('slug', flat=True))
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertIn('glow-salon', slugs)
        self.assertIn('other-spa-2', slugs)

    def test_public_api_works_by_slug_and_by_old_id(self):
        by_slug = self.client.get('/bk/public/glow-salon/')
        self.assertEqual(by_slug.status_code, 200)
        self.assertEqual(by_slug.json()['slug'], 'glow-salon')
        by_id = self.client.get(f'/bk/public/{self.business.id}/')
        self.assertEqual(by_id.json()['slug'], 'glow-salon')
        self.assertEqual(self.client.get('/bk/public/GLOW-SALON/').status_code, 200)
        self.assertEqual(self.client.get('/bk/public/no-such-place/').status_code, 404)
        day = next_weekday(0).isoformat()
        avail = self.client.get('/bk/public/glow-salon/availability/', {'service': self.service.id, 'date': day})
        self.assertEqual(avail.status_code, 200)

    def test_owner_can_edit_slug_with_validation(self):
        self.login()
        url = f'/bn/business/{self.business.id}/'
        ok = self.client.patch(url, {'slug': 'Glow-Westlands'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['slug'], 'glow-westlands')
        for bad in ('other-spa', 'dashboard', '12345', 'a', 'has space', '-dash'):
            response = self.client.patch(url, {'slug': bad}, format='json')
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn('slug', response.json())
        # Saving other fields keeps the slug.
        self.client.patch(url, {'business_description': 'New'}, format='json')
        self.business.refresh_from_db()
        self.assertEqual(self.business.slug, 'glow-westlands')

    def test_notification_link_uses_slug(self):
        from notifications.services import booking_page_link
        self.assertTrue(booking_page_link(self.business).endswith('/book/glow-salon'))


class OnlineBookingVisibilityTests(VeloraTestCase):
    """A customer books online; the owner must see the booking and how to reach them."""

    def public_book(self, start, **extra):
        payload = {
            'service': self.service.id, 'start': start.isoformat(), 'full_name': 'Achieng Otieno',
            'email': 'achieng@example.com', 'phone_number': '+254 722 000 111', 'source': 'instagram',
        }
        payload.update(extra)
        with self.captureOnCommitCallbacks(execute=True):
            return APIClient().post('/bk/public/glow-salon/bookings/', payload, format='json')

    def test_contact_details_are_required_online(self):
        day = next_weekday(0, weeks_ahead=2)
        for missing in ('full_name', 'email', 'phone_number'):
            response = self.public_book(at(day, 10), **{missing: ''})
            self.assertEqual(response.status_code, 400, missing)
            self.assertIn(missing, response.json())
        self.assertEqual(self.public_book(at(day, 10), phone_number='call me').status_code, 400)

    def test_owner_sees_far_future_online_booking_with_customer_details(self):
        far = next_weekday(2, weeks_ahead=5)  # well past the default 7-day window
        response = self.public_book(at(far, 11))
        self.assertEqual(response.status_code, 201, response.content)

        self.login()
        newest = self.client.get('/bk/bookings/', {'business': self.business.id, 'ordering': '-created_at',
                                                   'limit': 5}).json()
        self.assertEqual(newest[0]['customer_name'], 'Achieng Otieno')
        self.assertEqual(newest[0]['customer_phone'], '+254 722 000 111')
        self.assertEqual(newest[0]['customer_email'], 'achieng@example.com')
        self.assertEqual(newest[0]['channel'], 'online')

        upcoming = self.client.get('/bk/bookings/', {'business': self.business.id,
                                                     'date_from': timezone.now().date().isoformat()}).json()
        self.assertIn(newest[0]['id'], [b['id'] for b in upcoming])
        since = (timezone.now() - timedelta(minutes=5)).isoformat()
        recent = self.client.get('/bk/bookings/', {'business': self.business.id, 'channel': 'online',
                                                   'booked_since': since}).json()
        self.assertEqual(len(recent), 1)

        customers = self.client.get('/bk/customers/', {'business': self.business.id,
                                                       'search': 'Achieng'}).json()
        self.assertEqual(customers[0]['phone_number'], '+254 722 000 111')
        self.assertEqual(customers[0]['first_channel'], 'instagram')

        # The business inbox gets an email with the customer's contact details.
        alert = Notification.objects.get(event=Notification.Event.STAFF_NEW_BOOKING, recipient_type='business')
        self.assertEqual(alert.to_address, 'glow@example.com')
        self.assertIn('+254 722 000 111', alert.body)
        self.assertIn('achieng@example.com', alert.body)

    def test_bad_list_params_are_rejected(self):
        self.login()
        for params in ({'ordering': 'price'}, {'booked_since': 'yesterday'}, {'limit': 'ten'}):
            response = self.client.get('/bk/bookings/', {'business': self.business.id, **params})
            self.assertEqual(response.status_code, 400, params)

    def test_returning_customer_keeps_one_record(self):
        day = next_weekday(1, weeks_ahead=2)
        self.public_book(at(day, 10))
        self.public_book(at(day, 13), email='ACHIENG@example.com')
        self.assertEqual(Customer.objects.filter(business=self.business, full_name='Achieng Otieno').count(), 1)


@override_settings(RESEND_API_KEY='re_test', RESEND_FROM_EMAIL='bookings@getvelora.co.ke',
                   VELORA_NOTIFICATION_PROVIDERS={'email': 'resend', 'sms': 'console', 'whatsapp': 'console',
                                                  'push': 'console'})
class ResendProviderTests(VeloraTestCase):
    def make_notification(self, **extra):
        data = dict(business=self.business, event=Notification.Event.BOOKING_CONFIRMED, channel='email',
                    to_address='jane@example.com', subject='Booking confirmed', body='See you soon',
                    recipient_type='customer', recipient_name='Jane Doe')
        data.update(extra)
        return Notification.objects.create(**data)

    def fake_response(self, body):
        response = mock.MagicMock()
        response.read.return_value = body
        response.__enter__.return_value = response
        return response

    def test_sends_email_through_resend(self):
        from notifications import services as notify
        n = self.make_notification()
        with mock.patch('urllib.request.urlopen', return_value=self.fake_response(b'{"id": "em_123"}')) as urlopen:
            notify.send(n)
        n.refresh_from_db()
        self.assertEqual(n.status, Notification.Status.SENT)
        self.assertEqual(n.provider, 'resend')
        self.assertEqual(n.provider_message_id, 'em_123')
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, 'https://api.resend.com/emails')
        self.assertEqual(request.get_header('Authorization'), 'Bearer re_test')
        import json
        payload = json.loads(request.data)
        self.assertEqual(payload['from'], '"Glow Salon via Velora" <bookings@getvelora.co.ke>')
        self.assertEqual(payload['to'], ['jane@example.com'])
        self.assertEqual(payload['reply_to'], 'glow@example.com')
        self.assertTrue(payload['text'].startswith('See you soon\n'))
        self.assertIn('Velora is a product of Genmars Tech.', payload['text'])
        self.assertIn('See you soon', payload['html'])
        self.assertIn('Velora is a product of', payload['html'])
        self.assertIn('Genmars Tech', payload['html'])
        self.assertIn('Glow Salon', payload['html'])

    @override_settings(VELORA_EMAIL_FROM='info@genmars.example', VELORA_EMAIL_FROM_NAME='Velora')
    def test_sender_address_is_configurable(self):
        from notifications.providers import ResendProvider
        provider = ResendProvider()
        to_business = self.make_notification(recipient_type='business', to_address='glow@example.com')
        self.assertEqual(provider.payload(to_business)['from'], '"Velora" <info@genmars.example>')
        self.assertNotIn('reply_to', provider.payload(to_business))
        self.assertEqual(provider.payload(self.make_notification())['from'],
                         '"Glow Salon via Velora" <info@genmars.example>')

    def test_html_email_turns_links_into_buttons_and_escapes_text(self):
        from notifications.emails import render_html
        n = self.make_notification(body='Hi Jane, <b>see</b> you Friday.\nManage your booking: https://getvelora.co.ke/manage/abc\n— Glow Salon')
        html = render_html(n)
        self.assertIn('href="https://getvelora.co.ke/manage/abc"', html)
        self.assertIn('>Manage your booking</a>', html)
        self.assertIn('&lt;b&gt;see&lt;/b&gt;', html)
        self.assertIn('Warm regards,<br>Glow Salon', html)

    def test_html_email_for_the_business_shows_details_table_and_logo(self):
        from notifications.emails import render_html
        n = self.make_notification(recipient_type='business', body='New booking\nCustomer: Jane Doe\nPhone: +254711111111\nOpen in Velora: http://localhost:5173/dashboard/1/bookings?booking=1')
        html = render_html(n)
        self.assertIn('/brand/email-logo.png', html)
        self.assertIn('>Customer</td>', html)
        self.assertIn('>Open in Velora</a>', html)

    def test_resend_error_is_recorded_and_retried(self):
        import io
        import urllib.error
        from notifications import services as notify
        n = self.make_notification()
        error = urllib.error.HTTPError('https://api.resend.com/emails', 403, 'Forbidden', {},
                                       io.BytesIO(b'{"message": "domain not verified"}'))
        with mock.patch('urllib.request.urlopen', side_effect=error):
            notify.send(n)
        n.refresh_from_db()
        self.assertEqual(n.status, Notification.Status.QUEUED)
        self.assertIn('domain not verified', n.error)
        self.assertIsNotNone(n.next_attempt_at)

    def test_sms_still_only_logged(self):
        from notifications import services as notify
        n = self.make_notification(channel='sms', to_address='+254711111111')
        with mock.patch('urllib.request.urlopen') as urlopen:
            notify.send(n)
        urlopen.assert_not_called()
        n.refresh_from_db()
        self.assertEqual(n.provider, 'console')


class OverviewTests(VeloraTestCase):
    def test_overview_shows_the_days_bookings_and_free_gaps(self):
        self.book(at(self.monday, 10))
        self.book(at(self.monday, 14), customer=Customer.objects.create(business=self.business, full_name='Ann'))
        self.login()
        response = self.client.get('/bk/overview/', {'business': self.business.id, 'date': self.monday.isoformat()})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['stats']['today']['value'], 2)
        kinds = [(item['type'], item['start'][11:16]) for item in body['schedule']]
        # 09:00 free, 10:00 booked, 11:00-14:00 free, 14:00 booked, 15:00-18:00 free (Nairobi times)
        self.assertEqual(kinds, [('available', '09:00'), ('booking', '10:00'), ('available', '11:00'),
                                 ('booking', '14:00'), ('available', '15:00')])
        self.assertEqual(body['top_services'][0]['name'], 'Haircut')
        self.assertEqual(body['top_services'][0]['bookings'], 2)

    def test_setup_checklist_reflects_real_records(self):
        self.policy.hours_confirmed = False
        self.policy.save()
        self.login()
        steps = {s['key']: s['done'] for s in self.client.get(
            '/bk/overview/', {'business': self.business.id}).json()['setup']['steps']}
        self.assertEqual(steps, {'profile': False, 'services': True, 'team': True, 'hours': False, 'share': False})
        WorkingHours.objects.filter(business=self.business, weekday=5).update(end_time=time(14, 0))
        setup = self.client.get('/bk/overview/', {'business': self.business.id}).json()['setup']
        self.assertEqual(setup['completed'], 3)

    def test_performance_compares_with_the_previous_period(self):
        today = timezone.now().astimezone(NAIROBI).date()
        Booking.objects.create(
            business=self.business, customer=self.customer, service=self.service, staff=self.staff,
            start=at(today, 9), end=at(today, 10), block_start=at(today, 9), block_end=at(today, 10),
            status=Booking.Status.COMPLETED, price=Decimal('1500'),
        )
        before = today - timedelta(days=8)
        Booking.objects.create(
            business=self.business, customer=self.customer, service=self.service, staff=self.staff,
            start=at(before, 9), end=at(before, 10), block_start=at(before, 9), block_end=at(before, 10),
            status=Booking.Status.COMPLETED, price=Decimal('1000'),
        )
        self.login()
        body = self.client.get('/bk/overview/performance/', {'business': self.business.id, 'days': 7}).json()
        self.assertEqual(body['revenue']['value'], '1500.00')
        self.assertEqual(body['revenue']['previous'], '1000.00')
        self.assertEqual(body['revenue']['change_pct'], 50.0)
        self.assertEqual(body['bookings']['value'], 1)
        self.assertEqual(body['returning_clients']['value_pct'], 100.0)
        self.assertEqual(len(body['series']), 7)

    def test_payments_lists_recorded_payments(self):
        booking = self.book(at(self.monday, 10))
        services.record_payment(booking, amount=Decimal('400'), kind=Payment.Kind.DEPOSIT)
        self.login()
        body = self.client.get('/bk/payments/', {'business': self.business.id}).json()
        self.assertEqual(body['summary']['collected'], '400.00')
        self.assertEqual(body['summary']['outstanding'], '600.00')
        self.assertEqual(body['payments'][0]['customer_name'], 'Jane Doe')

    def test_other_owners_cannot_read_the_overview(self):
        self.login(self.other)
        for url in ('/bk/overview/', '/bk/overview/performance/', '/bk/payments/'):
            self.assertEqual(self.client.get(url, {'business': self.business.id}).status_code, 404, url)


class BookingReadinessTests(VeloraTestCase):
    def readiness(self):
        self.login()
        return self.client.get('/bk/overview/', {'business': self.business.id}).json()['readiness']

    def test_ready_when_someone_can_do_every_service(self):
        body = self.readiness()
        self.assertTrue(body['all_ready'])
        self.assertEqual(body['issues'], [])
        public = APIClient().get('/bk/public/glow-salon/').json()
        self.assertTrue(public['accepting_bookings'])
        self.assertTrue(public['services'][0]['bookable'])

    def test_no_team_blocks_online_booking(self):
        self.staff.delete()
        body = self.readiness()
        self.assertFalse(body['ready'])
        self.assertEqual([i['key'] for i in body['issues']], ['no_team'])
        public = APIClient().get('/bk/public/glow-salon/').json()
        self.assertFalse(public['accepting_bookings'])
        self.assertFalse(public['services'][0]['bookable'])
        response = APIClient().post('/bk/public/glow-salon/bookings/', {
            'service': self.service.id, 'start': at(self.monday, 10).isoformat(), 'full_name': 'Ann Guest',
            'email': 'ann@example.com', 'phone_number': '0711000000'}, format='json')
        self.assertEqual(response.json()['code'], 'not_ready')

    def test_service_nobody_is_skilled_for(self):
        massage = Service.objects.create(business=self.business, service_name='Neck massage',
                                         price=Decimal('800'), duration_minutes=30)
        self.staff.skills.add(self.service)
        body = self.readiness()
        self.assertTrue(body['ready'])
        self.assertFalse(body['all_ready'])
        self.assertEqual(body['unbookable_service_ids'], [massage.id])
        self.assertEqual(body['issues'][0]['key'], 'no_skill')
        self.assertIn('Neck massage', body['issues'][0]['text'])

    def test_no_working_hours(self):
        WorkingHours.objects.filter(business=self.business).update(is_closed=True)
        body = self.readiness()
        self.assertEqual([i['key'] for i in body['issues']], ['no_hours'])

    def test_overview_counts_waitlist(self):
        WaitlistEntry.objects.create(business=self.business, customer=self.customer, service=self.service,
                                     desired_date=self.monday)
        self.login()
        self.assertEqual(self.client.get('/bk/overview/', {'business': self.business.id}).json()['waitlist'], 1)

    def test_link_stays_closed_until_hours_are_confirmed(self):
        self.policy.hours_confirmed = False
        self.policy.save()
        body = self.readiness()
        self.assertFalse(body['ready'])
        self.assertEqual(body['issues'][0]['key'], 'hours_not_set')
        self.assertFalse(APIClient().get('/bk/public/glow-salon/').json()['accepting_bookings'])
        steps = {s['key']: s['done'] for s in self.client.get(
            '/bk/overview/', {'business': self.business.id}).json()['setup']['steps']}
        self.assertFalse(steps['hours'])
        # Keeping the default hours still counts once the owner confirms them.
        response = self.client.post(f'/bk/working-hours/confirm/?business={self.business.id}')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(self.readiness()['ready'])

    def test_cannot_confirm_when_closed_every_day(self):
        WorkingHours.objects.filter(business=self.business).update(is_closed=True)
        self.login()
        response = self.client.post(f'/bk/working-hours/confirm/?business={self.business.id}')
        self.assertEqual(response.status_code, 400)


class StaffWhatsAppTests(VeloraTestCase):
    """Staff with a WhatsApp number hear about bookings made for them, and see only their own."""

    def setUp(self):
        super().setUp()
        self.staff.staff_phone = '+254722000111'
        self.staff.save()
        self.bob = BusinessStaff.objects.create(
            business=self.business, staff_name='Bob Otieno', staff_email='bob@example.com', id_number='5678',
            staff_phone='0733000222',
        )

    def staff_msgs(self, booking, member=None):
        qs = Notification.objects.filter(booking=booking, channel='whatsapp', recipient_type='staff')
        if member is not None:
            qs = qs.filter(to_address=member.staff_phone.lstrip('+') if member.staff_phone.startswith('+')
                           else '254733000222')
        return qs

    def test_new_booking_alerts_the_assigned_staff_member_with_their_link(self):
        booking = self.book(at(self.monday, 10))
        msgs = self.staff_msgs(booking)
        self.assertEqual(list(msgs.values_list('to_address', flat=True)), ['254722000111'])
        msg = msgs.get()
        self.assertEqual(msg.event, 'staff_new_booking')
        self.assertIn('you have a new booking: Jane Doe, Haircut', msg.body)
        self.assertIn('waiting for confirmation', msg.body)
        self.assertIn(f'/team/{self.staff.schedule_token}', msg.body)
        self.assertEqual(msg.status, 'sent')

    def test_no_alert_without_phone_when_turned_off_or_team_alerts_off(self):
        self.staff.whatsapp_alerts = False
        self.staff.save()
        self.assertFalse(self.staff_msgs(self.book(at(self.monday, 9))).exists())
        self.staff.whatsapp_alerts = True
        self.staff.save()
        self.policy.notify_staff = False
        self.policy.save()
        self.assertFalse(self.staff_msgs(self.book(at(self.monday, 11))).exists())
        self.policy.notify_staff = True
        self.policy.save()
        self.staff.staff_phone = ''
        self.staff.save()
        self.assertFalse(self.staff_msgs(self.book(at(self.monday, 13))).exists())

    def test_owner_number_is_not_messaged_twice(self):
        from bots.models import BotSettings
        BotSettings.objects.create(business=self.business, alert_owner_whatsapp=True)
        self.staff.staff_phone = '0700000000'  # the business's own WhatsApp number
        self.staff.save()
        booking = self.book(at(self.monday, 10))
        self.assertFalse(self.staff_msgs(booking).exists())
        self.assertTrue(Notification.objects.filter(booking=booking, channel='whatsapp',
                                                    recipient_type='business').exists())

    def test_moved_cancelled_and_reassigned(self):
        booking = self.book(at(self.monday, 10))
        with self.captureOnCommitCallbacks(execute=True):
            services.reschedule_booking(booking, start=at(self.monday, 12), actor_type=BookingEvent.Actor.OWNER)
        moved = self.staff_msgs(booking).filter(event='staff_booking_changed').get()
        self.assertIn('has moved from', moved.body)

        with self.captureOnCommitCallbacks(execute=True):
            services.reschedule_booking(booking, start=at(self.monday, 14), staff=self.bob,
                                        actor_type=BookingEvent.Actor.OWNER)
        off = self.staff_msgs(booking).filter(to_address='254722000111', body__contains='off your list').get()
        self.assertIn('moved to someone else', off.body)
        new = self.staff_msgs(booking).filter(to_address='254733000222').get()
        self.assertEqual(new.event, 'staff_new_booking')
        self.assertIn(f'/team/{self.bob.schedule_token}', new.body)

        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(booking.__class__.objects.get(pk=booking.pk), actor_type=BookingEvent.Actor.CUSTOMER)
        cancelled = self.staff_msgs(booking).filter(to_address='254733000222', event='staff_booking_changed').get()
        self.assertIn('cancelled', cancelled.body)

    def test_whatsapp_template_for_staff_uses_the_update_template_without_buttons(self):
        from bots.providers import buttons_for, template_payload
        booking = self.book(at(self.monday, 10))
        msg = self.staff_msgs(booking).get()
        self.assertEqual(buttons_for(msg), [])
        payload = template_payload(msg)
        self.assertEqual(payload['template']['name'], 'velora_booking_update')
        params = [p['text'] for p in payload['template']['components'][0]['parameters']]
        self.assertEqual(params[0], 'Amina')
        self.assertEqual(params[1], 'Glow Salon')
        self.assertTrue(params[2].startswith('You have a new booking: Jane Doe'))
        self.assertIn(f'Your bookings: ', params[2])
        self.assertIn(str(self.staff.schedule_token), params[2])
        self.assertNotIn('— Glow Salon', params[2])
        self.assertEqual(len(payload['template']['components']), 1)

    def test_schedule_page_shows_only_their_bookings_without_contact_details(self):
        mine = self.book(at(self.monday, 10))
        self.book(at(self.monday, 10), staff=self.bob)
        cancelled = self.book(at(self.monday, 15))
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(cancelled, actor_type=BookingEvent.Actor.OWNER)
        res = self.client.get(f'/bk/public/team/{self.staff.schedule_token}/')
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data['staff_name'], 'Amina')
        self.assertEqual(data['business_name'], 'Glow Salon')
        self.assertEqual([b['id'] for b in data['bookings']], [mine.id])
        self.assertEqual(data['bookings'][0]['customer_name'], 'Jane Doe')
        self.assertNotIn('+254711111111', res.content.decode())
        self.assertNotIn('jane@example.com', res.content.decode())
        self.assertEqual(self.client.get('/bk/public/team/00000000-0000-0000-0000-000000000000/').status_code, 404)

    def test_owner_sees_link_can_reset_it_and_phone_is_normalised(self):
        self.login()
        res = self.client.get(f'/bn/staff/?business={self.business.id}')
        row = next(r for r in res.json() if r['id'] == self.staff.id)
        self.assertTrue(row['schedule_link'].endswith(f'/team/{self.staff.schedule_token}'))
        self.assertTrue(row['whatsapp_alerts'])
        old = self.staff.schedule_token
        res = self.client.post(f'/bn/staff/{self.staff.id}/reset-schedule-link/')
        self.assertEqual(res.status_code, 200)
        self.staff.refresh_from_db()
        self.assertNotEqual(self.staff.schedule_token, old)
        self.assertEqual(self.client.get(f'/bk/public/team/{old}/').status_code, 404)
        res = self.client.patch(f'/bn/staff/{self.staff.id}/', {'staff_phone': '0712 345 678',
                                                                'whatsapp_alerts': False}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['staff_phone'], '+254712345678')
        self.assertFalse(res.json()['whatsapp_alerts'])
        res = self.client.patch(f'/bn/staff/{self.staff.id}/', {'staff_phone': 'call me'}, format='json')
        self.assertEqual(res.status_code, 400)
        # Another owner cannot reset it.
        self.client.force_authenticate(self.other)
        self.assertIn(self.client.post(f'/bn/staff/{self.staff.id}/reset-schedule-link/').status_code, (403, 404))


class TimeFormatTests(VeloraTestCase):
    """Customers see times on the business's clock: its time zone, 12 or 24 hour, with a day-part hint."""

    def test_format_helpers(self):
        tz = ZoneInfo('Africa/Nairobi')
        self.assertEqual(services.format_clock(datetime(2026, 12, 7, 0, 5, tzinfo=tz), self.policy), '12:05 AM')
        self.assertEqual(services.format_clock(datetime(2026, 12, 7, 12, 0, tzinfo=tz), self.policy), '12:00 PM')
        self.assertEqual(services.format_clock(datetime(2026, 12, 7, 19, 30, tzinfo=tz), self.policy), '7:30 PM')
        self.policy.time_format = '24h'
        self.assertEqual(services.format_clock(datetime(2026, 12, 7, 7, 30, tzinfo=tz), self.policy), '07:30')
        self.assertEqual(services.format_clock(datetime(2026, 12, 7, 19, 30, tzinfo=tz), self.policy), '19:30')
        periods = {h: services.day_period(time(h)) for h in (0, 4, 5, 11, 12, 16, 17, 20, 21, 23)}
        self.assertEqual(periods, {0: 'night', 4: 'night', 5: 'morning', 11: 'morning', 12: 'afternoon',
                                   16: 'afternoon', 17: 'evening', 20: 'evening', 21: 'night', 23: 'night'})

    def test_when_uses_business_time_zone_not_utc(self):
        utc_start = datetime(2026, 12, 7, 11, 30, tzinfo=ZoneInfo('UTC'))  # 14:30 in Nairobi
        self.assertEqual(services.format_when(utc_start, self.policy), 'Mon 7 Dec 2026 at 2:30 PM (afternoon)')
        self.policy.timezone = 'Europe/London'
        self.policy.time_format = '24h'
        self.assertEqual(services.format_when(utc_start, self.policy), 'Mon 7 Dec 2026 at 11:30 (morning)')

    def test_public_endpoints_carry_the_clock_setting(self):
        self.policy.time_format = '24h'
        self.policy.save()
        info = self.client.get('/bk/public/glow-salon/').json()
        self.assertEqual(info['policy']['time_format'], '24h')
        avail = self.client.get('/bk/public/glow-salon/availability/',
                                {'service': self.service.id, 'date': self.monday.isoformat()}).json()
        self.assertEqual(avail['time_format'], '24h')
        self.assertEqual(avail['timezone'], 'Africa/Nairobi')
        self.assertTrue(avail['slots'])
        for slot in avail['slots']:
            local = datetime.fromisoformat(slot['start']).astimezone(ZoneInfo('Africa/Nairobi'))
            self.assertEqual(slot['label'], f'{local:%H:%M}')
            self.assertEqual(slot['period'], services.day_period(local))
        booking = self.book(datetime.combine(self.monday, time(15), tzinfo=ZoneInfo('Africa/Nairobi')))
        manage = self.client.get(f'/bk/public/manage/{booking.manage_token}/').json()
        self.assertEqual(manage['policy']['time_format'], '24h')

    def test_owner_can_switch_clock_format(self):
        self.login()
        ok = self.client.patch(f'/bk/policy/?business={self.business.id}', {'time_format': '24h'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['time_format'], '24h')
        bad = self.client.patch(f'/bk/policy/?business={self.business.id}', {'time_format': '36h'}, format='json')
        self.assertEqual(bad.status_code, 400)
