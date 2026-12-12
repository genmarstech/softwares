from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Business, Service


class BusinessListTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('owner@example.com', 'pass-12345', full_name='Owner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def make(self, name, services):
        business = Business.objects.create(
            business_owner=self.owner, business_name=name, business_description='',
            whatsapp_number='+254700000000', business_email='b@example.com',
        )
        for i in range(services):
            Service.objects.create(business=business, service_name=f'Service {i}', price=Decimal('500'), duration_minutes=30)
        return business

    def test_list_includes_service_count(self):
        self.make('Glow Salon', 3)
        self.make('Fade Barbers', 0)
        response = self.client.get('/bn/business/')
        self.assertEqual(response.status_code, 200)
        counts = {b['business_name']: b['service_count'] for b in response.json()}
        self.assertEqual(counts, {'Glow Salon': 3, 'Fade Barbers': 0})

    def test_detail_includes_service_count(self):
        business = self.make('Glow Salon', 2)
        response = self.client.get(f'/bn/business/{business.id}/')
        self.assertEqual(response.json()['service_count'], 2)
import io
import shutil
import tempfile
import uuid
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from .models import Business

MEDIA = tempfile.mkdtemp()


def photo(size=(3000, 2000), fmt='JPEG', name='phone-photo.jpg'):
    buf = io.BytesIO()
    Image.new('RGB', size, (120, 140, 110)).save(buf, format=fmt)
    return SimpleUploadedFile(name, buf.getvalue(), content_type=f'image/{fmt.lower()}')


@override_settings(MEDIA_ROOT=MEDIA)
class CreateBusinessTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Owner One')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def payload(self, **extra):
        return {
            'business_name': 'Glow Salon',
            'business_description': 'Hair and nails',
            'business_category': 'SC',
            'whatsapp_number': '+254700000000',
            'business_email': 'glow@example.com',
            'number_of_service_users': 2,
            **extra,
        }

    def test_retry_with_same_request_id_returns_the_first_business(self):
        request_id = str(uuid.uuid4())
        first = self.client.post('/bn/business/', self.payload(creation_request_id=request_id), format='multipart')
        self.assertEqual(first.status_code, 201, first.content)
        again = self.client.post('/bn/business/', self.payload(creation_request_id=request_id), format='multipart')
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['id'], first.json()['id'])
        self.assertEqual(Business.objects.filter(business_owner=self.owner).count(), 1)

    def test_a_new_attempt_still_reports_the_duplicate_name(self):
        self.client.post('/bn/business/', self.payload(creation_request_id=str(uuid.uuid4())), format='multipart')
        other = self.client.post('/bn/business/', self.payload(creation_request_id=str(uuid.uuid4())), format='multipart')
        self.assertEqual(other.status_code, 400)
        self.assertIn('business_name', other.json())

    def test_works_without_a_request_id(self):
        response = self.client.post('/bn/business/', self.payload(), format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        # Opening hours and the booking policy are created with the business.
        from bookings.models import WorkingHours
        self.assertEqual(WorkingHours.objects.filter(business_id=response.json()['id']).count(), 7)

    def test_large_phone_photo_logo_is_scaled_down(self):
        response = self.client.post(
            '/bn/business/', self.payload(business_logo=photo()), format='multipart',
        )
        self.assertEqual(response.status_code, 201, response.content)
        business = Business.objects.get(pk=response.json()['id'])
        with Image.open(business.business_logo.path) as stored:
            self.assertLessEqual(max(stored.size), 512)

    def test_transparent_png_logo_keeps_transparency(self):
        buf = io.BytesIO()
        Image.new('RGBA', (1200, 1200), (0, 0, 0, 0)).save(buf, format='PNG')
        logo = SimpleUploadedFile('logo.png', buf.getvalue(), content_type='image/png')
        response = self.client.post('/bn/business/', self.payload(business_logo=logo), format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        business = Business.objects.get(pk=response.json()['id'])
        self.assertTrue(business.business_logo.name.endswith('.png'))
        with Image.open(business.business_logo.path) as stored:
            self.assertEqual(stored.mode, 'RGBA')
            self.assertLessEqual(max(stored.size), 512)


class ResetVeloraTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        owner = get_user_model().objects.create_user('owner@example.com', 'pass-12345', full_name='Owner')
        Business.objects.create(
            business_owner=owner, business_name='Glow Salon', business_description='',
            whatsapp_number='+254700000000', business_email='b@example.com',
        )
        (Path(self.media) / 'logos').mkdir()
        (Path(self.media) / 'logos' / 'glow.png').write_bytes(b'png')

    def run_reset(self, *args):
        with self.settings(MEDIA_ROOT=self.media):
            call_command('reset_velora', *args, stdout=StringIO())

    def test_dry_run_deletes_nothing(self):
        self.run_reset()
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(Business.objects.count(), 1)
        self.assertTrue((Path(self.media) / 'logos' / 'glow.png').exists())

    def test_yes_empties_data_and_media_but_keeps_what_the_code_needs(self):
        permissions = Permission.objects.count()
        self.run_reset('--yes')
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertEqual(Business.objects.count(), 0)
        self.assertEqual(list(Path(self.media).iterdir()), [])
        self.assertEqual(Permission.objects.count(), permissions)
        self.assertTrue(ContentType.objects.exists())

    def test_keep_media_leaves_logos(self):
        self.run_reset('--yes', '--keep-media')
        self.assertEqual(Business.objects.count(), 0)
        self.assertTrue((Path(self.media) / 'logos' / 'glow.png').exists())


WORK_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=WORK_MEDIA)
class WorkPhotoTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(WORK_MEDIA, ignore_errors=True)

    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user('owner@example.com', 'pass-12345', full_name='Owner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.business = Business.objects.create(
            business_owner=self.owner, business_name='Glow Salon', business_description='Hair',
            whatsapp_number='+254700000000', business_email='b@example.com')
        self.service = Service.objects.create(
            business=self.business, service_name='Knotless braids', price=Decimal('3500'), duration_minutes=180)

    def upload(self, **extra):
        data = {'business': self.business.id, 'image': photo(size=(4000, 3000)), **extra}
        return self.client.post('/bn/work/', data, format='multipart')

    def test_upload_is_shrunk_and_gets_a_thumbnail(self):
        from .models import WorkPhoto
        response = self.upload(caption=' Fresh knotless ', service=self.service.id)
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['caption'], 'Fresh knotless')
        self.assertEqual(body['service_name'], 'Knotless braids')
        self.assertEqual((body['width'], body['height']), (1600, 1200))
        photo_row = WorkPhoto.objects.get()
        with Image.open(photo_row.thumbnail.path) as thumb:
            self.assertEqual(max(thumb.size), 640)
        self.assertTrue(body['thumbnail_url'].startswith('http'))

    def test_newest_first_and_reorder(self):
        first = self.upload().json()['id']
        second = self.upload().json()['id']
        listed = self.client.get(f'/bn/work/?business={self.business.id}').json()
        self.assertEqual([p['id'] for p in listed], [second, first])
        reordered = self.client.post('/bn/work/reorder/', {'business': self.business.id, 'order': [first, second]}, format='json')
        self.assertEqual([p['id'] for p in reordered.json()], [first, second])

    def test_public_page_shows_visible_photos_only(self):
        shown = self.upload(caption='Shown', service=self.service.id).json()['id']
        hidden = self.upload(caption='Hidden').json()['id']
        self.client.patch(f'/bn/work/{hidden}/', {'is_visible': False}, format='json')
        public = APIClient().get(f'/bk/public/{self.business.slug}/').json()
        self.assertEqual([p['id'] for p in public['work']], [shown])
        self.assertEqual(public['work'][0]['service'], self.service.id)

    def test_other_owners_cannot_touch_photos(self):
        pid = self.upload().json()['id']
        other = get_user_model().objects.create_user('other@example.com', 'pass-12345', full_name='Other')
        client = APIClient()
        client.force_authenticate(other)
        self.assertEqual(client.delete(f'/bn/work/{pid}/').status_code, 404)
        upload = client.post('/bn/work/', {'business': self.business.id, 'image': photo()}, format='multipart')
        self.assertEqual(upload.status_code, 400)

    def test_service_must_belong_to_the_business(self):
        other_biz = Business.objects.create(
            business_owner=self.owner, business_name='Fade', business_description='',
            whatsapp_number='+254700000001', business_email='f@example.com')
        other_service = Service.objects.create(business=other_biz, service_name='Fade', price=Decimal('300'), duration_minutes=30)
        self.assertEqual(self.upload(service=other_service.id).status_code, 400)

    def test_not_a_photo(self):
        bad = SimpleUploadedFile('notes.jpg', b'not an image', content_type='image/jpeg')
        response = self.client.post('/bn/work/', {'business': self.business.id, 'image': bad}, format='multipart')
        self.assertEqual(response.status_code, 400)

    def test_delete_removes_files(self):
        from .models import WorkPhoto
        pid = self.upload().json()['id']
        paths = [WorkPhoto.objects.get().image.path, WorkPhoto.objects.get().thumbnail.path]
        self.assertEqual(self.client.delete(f'/bn/work/{pid}/').status_code, 204)
        self.assertFalse(any(Path(p).exists() for p in paths))

    @override_settings(VELORA_PAYWALL_ENABLED=True)
    def test_plan_limit(self):
        from datetime import timedelta
        from unittest import mock
        from django.utils import timezone
        from billing.models import Subscription
        Subscription.objects.create(owner=self.owner, plan='basic', paid_until=timezone.now() + timedelta(days=30))
        from billing import plans as plan_mod
        small = plan_mod.Plan('basic', 'Basic', 400, 2, 5, None, max_work_photos_per_business=1)
        with mock.patch.dict(plan_mod.PLANS, {'basic': small}):
            self.assertEqual(self.upload().status_code, 201)
            response = self.upload()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['limit'], 'work_photos')


@override_settings(MEDIA_ROOT=MEDIA, VELORA_API_URL='https://api.getvelora.co.ke')
class LogoStaysTests(TestCase):
    """A logo uploaded once is still there, at an https address, on every later visit."""

    def setUp(self):
        self.owner = get_user_model().objects.create_user('logo@example.com', 'pass-12345', full_name='Logo Owner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        response = self.client.post('/bn/business/', {
            'business_name': 'Glow Salon', 'business_description': 'Hair', 'business_category': 'SC',
            'whatsapp_number': '+254700000000', 'business_email': 'glow@example.com',
            'business_logo': photo(size=(300, 300)),
        }, format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        self.business = Business.objects.get(pk=response.json()['id'])

    def test_logo_address_is_absolute_https_everywhere(self):
        listed = self.client.get('/bn/business/').json()
        rows = listed['results'] if isinstance(listed, dict) else listed
        self.assertTrue(rows[0]['business_logo'].startswith('https://api.getvelora.co.ke/media/business_logos/'))
        public = APIClient().get(f'/bk/public/{self.business.slug}/').json()
        self.assertEqual(public['business_logo'], rows[0]['business_logo'])

    def test_saving_the_profile_without_a_new_logo_keeps_the_old_one(self):
        before = self.business.business_logo.name
        response = self.client.patch(f'/bn/business/{self.business.id}/', {
            'business_name': 'Glow Salon & Spa',
        }, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        self.business.refresh_from_db()
        self.assertEqual(self.business.business_logo.name, before)
        self.assertTrue(response.json()['business_logo'].endswith(before.split('/')[-1]))

    def test_logo_survives_logout_and_login(self):
        client = APIClient()
        self.assertTrue(client.login(email='logo@example.com', password='pass-12345'))
        client.logout()
        client.login(email='logo@example.com', password='pass-12345')
        listed = client.get('/bn/business/').json()
        rows = listed['results'] if isinstance(listed, dict) else listed
        self.assertIsNotNone(rows[0]['business_logo'])

    def test_check_media_reports_missing_files(self):
        from django.core.management import call_command
        out = io.StringIO()
        call_command('check_media', stdout=out)
        self.assertIn('0 file(s) missing', out.getvalue())
        self.business.business_logo.storage.delete(self.business.business_logo.name)
        out = io.StringIO()
        call_command('check_media', stdout=out)
        self.assertIn('1 file(s) missing', out.getvalue())


@override_settings(MEDIA_ROOT=MEDIA)
class BusinessTypeTests(TestCase):
    """"What do you do?": the specific trade, which sets the broader category."""

    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user('types@example.com', 'pass-12345', full_name='Owner Types')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def create(self, **extra):
        data = {
            'business_name': 'Ink House', 'business_description': 'Fine line work', 'whatsapp_number': '+254700000000',
            'business_email': 'ink@example.com', **extra,
        }
        return self.client.post('/bn/business/', data, format='multipart')

    def test_type_sets_the_category(self):
        response = self.create(business_type='tattoo')
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['business_category'], 'SPC')
        self.assertEqual(body['business_type_label'], 'Tattoo & piercing')

    def test_trades_beyond_beauty_get_other_services(self):
        response = self.create(business_type='carwash', business_category='SC')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['business_category'], 'OTH')

    def test_other_needs_their_own_words(self):
        response = self.create(business_type='other')
        self.assertEqual(response.status_code, 400)
        self.assertIn('business_type_other', response.json())
        response = self.create(business_type='other', business_type_other='  Dog   grooming ')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['business_type_label'], 'Dog grooming')

    def test_unknown_type_is_refused(self):
        self.assertEqual(self.create(business_type='rocket-science').status_code, 400)

    def test_blank_type_and_no_category_asks_to_pick(self):
        response = self.create(business_type='')
        self.assertEqual(response.status_code, 400)
        self.assertIn('business_type', response.json())

    def test_category_only_still_works_for_older_clients(self):
        response = self.create(business_category='BSC')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['business_type'], '')
        self.assertEqual(response.json()['business_type_label'], 'Barbershop')

    def test_changing_type_in_settings_moves_category_and_clears_other_text(self):
        business_id = self.create(business_type='other', business_type_other='Dog grooming').json()['id']
        response = self.client.patch(f'/bn/business/{business_id}/', {'business_type': 'nails'}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        business = Business.objects.get(pk=business_id)
        self.assertEqual((business.business_type, business.business_category, business.business_type_other),
                         ('nails', 'SPC', ''))

    def test_public_booking_page_shows_the_type(self):
        slug = self.create(business_type='photography').json()['slug']
        body = APIClient().get(f'/bk/public/{slug}/').json()
        self.assertEqual(body.get('business_type'), 'photography')
        self.assertEqual(body.get('business_type_label'), 'Photography')
