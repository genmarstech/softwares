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
