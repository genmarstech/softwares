"""Emails for support tickets: the team hears about new tickets, owners hear about replies."""

import logging
import threading

from django.conf import settings
from django.contrib.auth import get_user_model

logger = logging.getLogger('velora.ops')


def team_addresses():
    configured = [a.strip() for a in getattr(settings, 'VELORA_SUPPORT_EMAILS', '').split(',') if a.strip()]
    if configured:
        return configured
    # No list set: every active Velora staff account.
    return list(get_user_model().objects.filter(is_staff=True, is_active=True).values_list('email', flat=True))


def _send(to, subject, body):
    from notifications.emails import render_email, text_footer_for
    from notifications.providers import get_provider

    if not to:
        return
    html = render_email(subject=subject, body=body)
    text = f'{body}\n\n{text_footer_for(None, False)}'
    from_name = getattr(settings, 'VELORA_EMAIL_FROM_NAME', 'Velora') or 'Velora'

    def deliver():
        for address in to:
            try:
                get_provider('email').send_email(to=address, subject=subject, text=text, html=html, from_name=from_name)
            except Exception:  # noqa: BLE001
                logger.exception('Support email to %s failed', address)

    if getattr(settings, 'VELORA_NOTIFICATIONS_ASYNC', False):
        threading.Thread(target=deliver, name='velora-support-email', daemon=True).start()
    else:
        deliver()


def ticket_created(ticket, first_message):
    owner = ticket.owner
    business = f'\nBusiness: {ticket.business.business_name}' if ticket.business else ''
    body = (
        f'{owner.full_name or owner.email} opened a support ticket.\n\n'
        f'Ticket: {ticket.reference}\nCategory: {ticket.get_category_display()}\n'
        f'From: {owner.email}{business}\n\n{first_message[:1500]}\n\n'
        f'Open ticket: {settings.FRONTEND_URL}/admin/tickets/{ticket.pk}'
    )
    _send(team_addresses(), f'[{ticket.reference}] {ticket.subject}', body)


def owner_replied(ticket, message):
    body = (
        f'{ticket.owner.full_name or ticket.owner.email} replied on {ticket.reference}.\n\n{message[:1500]}\n\n'
        f'Open ticket: {settings.FRONTEND_URL}/admin/tickets/{ticket.pk}'
    )
    targets = [ticket.assigned_to.email] if ticket.assigned_to and ticket.assigned_to.is_active else team_addresses()
    _send(targets, f'Re: [{ticket.reference}] {ticket.subject}', body)


def staff_replied(ticket, message):
    name = (ticket.owner.full_name or '').split(' ')[0] or 'there'
    body = (
        f'Hi {name},\n\nThe Velora team replied to your support ticket "{ticket.subject}" ({ticket.reference}).\n\n'
        f'{message[:2000]}\n\n'
        f'View and reply: {settings.FRONTEND_URL}/support/{ticket.pk}\n\n'
        f'— The Velora team'
    )
    _send([ticket.owner.email], f'Re: {ticket.subject} [{ticket.reference}]', body)
