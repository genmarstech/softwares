from django.conf import settings
from django.db import models


class OwnerReleaseState(models.Model):
    """Which release notes an owner has seen in the workspace, and whether they want update emails."""

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='release_state')
    seen_version = models.CharField(max_length=20, blank=True, default='')
    welcomed = models.BooleanField(
        default=False, help_text='Has seen the welcome tour a new owner gets on their first visit to the workspace.'
    )
    product_emails = models.BooleanField(
        default=True, help_text='Emails about major Velora updates. Owners can turn these off from the email.'
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'owner release state'

    def __str__(self):
        return f'{self.owner} saw {self.seen_version or "nothing yet"}'


class ReleaseEmail(models.Model):
    """One announcement email sent to one owner, so a release is never emailed twice."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='release_emails')
    version = models.CharField(max_length=20)
    to_address = models.EmailField()
    provider_id = models.CharField(max_length=120, blank=True, default='')
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-sent_at']
        constraints = [models.UniqueConstraint(fields=['owner', 'version'], name='unique_release_email_per_owner')]

    def __str__(self):
        return f'{self.version} to {self.to_address}'
