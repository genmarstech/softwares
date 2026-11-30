import uuid

from django.db import models
from django.conf import settings
from django.db.models import UniqueConstraint

# Create your models here.

class Business(models.Model):

    class BusinessChoices(models.TextChoices):
        SALON_CATEGORY = 'SC', 'Salon Category'
        BARBER_SHOP_CATEGORY = 'BSC', 'Barbershop Category'
        SPA_CATEGORY = 'SP', 'Spa Category'
        BEAUTY_CLINIC_CATEGORY = 'BCC', 'Beauty Clinic Category'
        SALON_PROFESSIONAL_CATEGORY = 'SPC', 'Beauty Professionals Category'

    business_owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    business_name = models.CharField(max_length=255)
    # Public booking link: /book/<slug>, e.g. /book/glow-salon
    slug = models.SlugField(max_length=80, unique=True)
    business_description = models.TextField()
    business_category = models.CharField(max_length=3, choices=BusinessChoices.choices, default=BusinessChoices.SALON_CATEGORY)
    whatsapp_number = models.CharField(max_length=20)
    business_email = models.EmailField()
    business_logo = models.ImageField(upload_to='business_logos/%y/%m/%d/', blank=True, null=True)
    number_of_service_users = models.PositiveIntegerField(
        default=1,
        help_text='How many people deliver services at this business',
    )
    # Sent by the onboarding form with every "Create business" attempt. A retry after
    # a timeout carries the same id, so it returns the business the first attempt
    # made instead of creating a second one.
    creation_request_id = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


    class Meta:
        constraints = [
            UniqueConstraint(
                fields=['business_owner', 'creation_request_id'],
                name='unique_owner_business_creation_request',
            ),
            # This prevents the SAME owner from creating the SAME business name under the SAME category twice.
            UniqueConstraint(
                fields=['business_owner', 'business_name', 'business_category'],
                name='unique_owner_business_category',
            )
        ]
    
    def save(self, *args, **kwargs):
        if not self.slug:
            from .slugs import unique_business_slug
            self.slug = unique_business_slug(self.business_name, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Business {self.business_name} under {self.business_category}"


class Service(models.Model):
  business = models.ForeignKey(
      Business, on_delete=models.CASCADE, related_name='services'
  )
  service_name = models.CharField(max_length=255)
  service_description = models.TextField(blank=True, null=True)
  price = models.DecimalField(max_digits=10, decimal_places=2)
  duration_minutes = models.PositiveIntegerField(
      help_text='Duration of the service in minutes'
  )
  buffer_before_minutes = models.PositiveIntegerField(
      default=0, help_text='Preparation time blocked before the appointment'
  )
  buffer_after_minutes = models.PositiveIntegerField(
      default=0, help_text='Cleanup time blocked after the appointment'
  )
  deposit_amount = models.DecimalField(
      max_digits=10, decimal_places=2, null=True, blank=True,
      help_text='Fixed deposit for this service. Empty uses the business deposit percentage.',
  )
  resource = models.ForeignKey(
      'bookings.Resource', on_delete=models.SET_NULL, null=True, blank=True,
      related_name='services',
      help_text='Room or equipment this service needs',
  )
  is_available = models.BooleanField(default=True)
  created_at = models.DateTimeField(auto_now_add=True)
  updated_at = models.DateTimeField(auto_now=True)

  @property
  def business_category(self):
    #  dynamically render the business category from the linked business
     return self.business.business_category

  class Meta:
    constraints = [
        # This prevents a specific business from creating duplicate service names
        UniqueConstraint(
            fields=['business', 'service_name'],
            name='unique_service_per_business',
        )
    ]

  def __str__(self):
    return f'{self.service_name} ({self.business.business_name})'


class BusinessStaff(models.Model):

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name="business_staff"
    )

    staff_name = models.CharField(max_length=100)
    staff_email = models.EmailField()
    id_number = models.CharField(max_length=8)
    staff_phone = models.CharField(max_length=20, blank=True, default='')

    # Services this staff member can perform. Empty means they can perform every service.
    skills = models.ManyToManyField(
        'Service', blank=True, related_name='skilled_staff'
    )

    is_available = models.BooleanField(default=True)

    # WhatsApp messages to staff_phone when a booking is made for them, moved,
    # reassigned or cancelled. Follows the business's "Team alerts" setting too.
    whatsapp_alerts = models.BooleanField(default=True)

    # Private link (/team/<token>) that shows this staff member only their own
    # bookings. The owner can reset it from the Team page if it gets passed on.
    schedule_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def business_category(self):
        return self.business.business_category

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=["business", "staff_email"],
                name="unique_staff_email_per_business"
            ),
            UniqueConstraint(
                fields=["business", "id_number"],
                name="unique_staff_id_per_business"
            ),
        ]

    def __str__(self):
        return f"{self.staff_name} working at {self.business}"




