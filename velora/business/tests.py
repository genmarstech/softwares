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
