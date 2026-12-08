"""Velora operations: everything the Velora team needs to see what happens on the platform.

- ``ErrorEvent`` / ``ErrorOccurrence``: errors users hit, from the browser and from the server,
  grouped by fingerprint so one bug is one row with a count.
- ``ActivityLog``: who did what, when, from where (the audit trail).
- ``SupportTicket`` / ``TicketMessage``: owners ask for help, the team answers.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class ErrorEvent(models.Model):
    class Source(models.TextChoices):
        FRONTEND = 'frontend', 'Browser'
        BACKEND = 'backend', 'Server'
        API = 'api', 'Rejected request'
        JOB = 'job', 'Background job'

    class Level(models.TextChoices):
        ERROR = 'error', 'Error'
        WARNING = 'warning', 'Warning'

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        RESOLVED = 'resolved', 'Resolved'
        IGNORED = 'ignored', 'Ignored'

    fingerprint = models.CharField(max_length=64, unique=True)
    source = models.CharField(max_length=20, choices=Source.choices)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.ERROR)
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True, default='')
    culprit = models.CharField(max_length=255, blank=True, default='', help_text='Page, API route or code location')
    stack = models.TextField(blank=True, default='')
    count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    regressed = models.BooleanField(default=False, help_text='Came back after it was marked resolved')
    note = models.TextField(blank=True, default='')
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-last_seen']

    def __str__(self):
        return f'{self.get_source_display()}: {self.title}'


class ErrorOccurrence(models.Model):
    """One time an error happened, with who hit it and where. Only the latest few are kept."""

    error = models.ForeignKey(ErrorEvent, on_delete=models.CASCADE, related_name='occurrences')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    business = models.ForeignKey(
        'business.Business', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    url = models.CharField(max_length=500, blank=True, default='')
    method = models.CharField(max_length=10, blank=True, default='')
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    message = models.TextField(blank=True, default='')
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default='')
    release = models.CharField(max_length=40, blank=True, default='')
    context = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']


class ActivityLog(models.Model):
    class Level(models.TextChoices):
        INFO = 'info', 'Info'
        WARNING = 'warning', 'Warning'
        CRITICAL = 'critical', 'Critical'

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    actor_label = models.CharField(max_length=255, blank=True, default='')
    category = models.CharField(max_length=30, db_index=True)
    action = models.CharField(max_length=60, db_index=True)
    summary = models.CharField(max_length=500)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.INFO, db_index=True)
    business = models.ForeignKey(
        'business.Business', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    business_label = models.CharField(max_length=255, blank=True, default='')
    target_type = models.CharField(max_length=60, blank=True, default='')
    target_id = models.CharField(max_length=64, blank=True, default='')
    changes = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default='')
    path = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['target_type', 'target_id'])]

    def __str__(self):
        return f'{self.created_at:%Y-%m-%d %H:%M} {self.action}: {self.summary}'


class SupportTicket(models.Model):
    class Category(models.TextChoices):
        BOOKINGS = 'bookings', 'Bookings and calendar'
        BOOKING_PAGE = 'booking_page', 'Booking page and link'
        PAYMENTS = 'payments', 'Payments, plan and M-Pesa'
        MESSAGES = 'messages', 'WhatsApp, email and reminders'
        ACCOUNT = 'account', 'Account and logging in'
        TEAM = 'team', 'Team, services and hours'
        BUG = 'bug', 'Something is broken'
        FEATURE = 'feature', 'Idea or feature request'
        OTHER = 'other', 'Something else'

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        IN_PROGRESS = 'in_progress', 'In progress'
        WAITING = 'waiting', 'Waiting on you'
        RESOLVED = 'resolved', 'Resolved'
        CLOSED = 'closed', 'Closed'

    class Priority(models.TextChoices):
        LOW = 'low', 'Low'
        NORMAL = 'normal', 'Normal'
        HIGH = 'high', 'High'
        URGENT = 'urgent', 'Urgent'

    OPEN_STATUSES = (Status.OPEN, Status.IN_PROGRESS, Status.WAITING)

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='support_tickets')
    business = models.ForeignKey(
        'business.Business', on_delete=models.SET_NULL, null=True, blank=True, related_name='support_tickets'
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    subject = models.CharField(max_length=160)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN, db_index=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_tickets',
        limit_choices_to={'is_staff': True},
    )
    context = models.JSONField(default=dict, blank=True, help_text='Page, app version and browser when it was opened')
    owner_read_at = models.DateTimeField(null=True, blank=True)
    staff_read_at = models.DateTimeField(null=True, blank=True)
    last_owner_message_at = models.DateTimeField(null=True, blank=True)
    last_staff_message_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    @property
    def reference(self):
        return f'VEL-{self.pk:05d}' if self.pk else 'VEL-new'

    def __str__(self):
        return f'{self.reference} {self.subject}'


class TicketMessage(models.Model):
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name='messages')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    from_staff = models.BooleanField(default=False)
    internal = models.BooleanField(default=False, help_text='Team note: the owner never sees it')
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
