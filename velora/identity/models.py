from django.conf import settings

from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager


class FirstUserManager(BaseUserManager):

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email is required")

        email = self.normalize_email(email)

        user = self.model(
            email=email,
            **extra_fields
        )

        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError("Superuser must have is_staff=True")

        if extra_fields.get('is_superuser') is not True:
            raise ValueError("Superuser must have is_superuser=True")

        return self.create_user(email, password, **extra_fields)


class FirstUser(AbstractUser):

    username = None

    full_name = models.CharField(max_length=255)

    email = models.EmailField(unique=True)

    phone_number = models.CharField(
        max_length=20,
        blank=True,
        default=''
    )

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = 'email'

    REQUIRED_FIELDS = ['full_name']

    objects = FirstUserManager()

    def __str__(self):
        return f"{self.full_name} ({self.email})"


class OnboardingProgress(models.Model):
    """Where an owner is in "Set up your business", so closing the tab loses nothing.

    One row per owner, for the business they are setting up now. ``draft`` holds the
    forms they have typed into but not yet saved (the business profile before it is
    created, a half-written service or team member). Saved things (the business, its
    services, staff and hours) live in their own tables; this only says which step to
    open and what to put back in the boxes. ``completed_at`` is set when they finish,
    and the next "Add a business" starts the row over.
    """

    STEPS = 4

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='onboarding_progress'
    )
    business = models.ForeignKey(
        'business.Business', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    step = models.PositiveSmallIntegerField(default=1)
    draft = models.JSONField(default=dict, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def active(self):
        # A business deleted part-way (business set to NULL) with nothing typed is not worth resuming.
        return self.completed_at is None and (self.business_id is not None or bool(self.draft))

    def __str__(self):
        state = 'finished' if self.completed_at else f'step {self.step}'
        return f'Onboarding of {self.user} ({state})'
