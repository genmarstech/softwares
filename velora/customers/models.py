from django.contrib.auth.hashers import check_password, make_password
from django.db import models


class CustomerAccount(models.Model):
    """One person who books with Velora businesses.

    The account is shared across businesses: each business they join gets its
    own ``bookings.Customer`` record (linked through ``Customer.account``), so
    every business keeps its own notes and preferences for them.

    The phone number is the identity. Future WhatsApp and Telegram bots find
    the account by the number they see, so it is unique and stored in E.164.
    """

    phone_number = models.CharField(max_length=20, unique=True, help_text='E.164, e.g. +254712345678')
    full_name = models.CharField(max_length=255)
    email = models.EmailField(blank=True, default='')
    password = models.CharField(max_length=128)
    # Set when the person proved they own the number: WhatsApp messages come from
    # the number itself, and Telegram shares a contact only for the user's own number.
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    # Google's id for the person, set the first time they sign in with Google. Found by
    # this before email, so changing the email on the account does not lose the link.
    google_sub = models.CharField(max_length=255, unique=True, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    last_login = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def set_password(self, raw_password):
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        def upgrade(raw):
            self.set_password(raw)
            self.save(update_fields=['password'])
        return check_password(raw_password, self.password, upgrade)

    @property
    def phone_verified(self):
        return self.phone_verified_at is not None

    def __str__(self):
        return f'{self.full_name} ({self.phone_number})'
