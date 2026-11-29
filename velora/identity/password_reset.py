"""Forgot password, shared by business owners (``identity``) and customers (``customers``).

How it stays safe:

- Links carry Django's password-reset tokens. A token is signed with SECRET_KEY, expires after
  ``PASSWORD_RESET_TIMEOUT`` seconds, and is tied to the current password hash and last login,
  so it stops working as soon as it is used (the password changes) or the person logs in.
  Nothing is stored in the database.
- The "send me a link" endpoints always answer with the same message, whether or not an account
  exists, and the email goes out on a background thread so the response time gives nothing away.
- Each account gets at most ``RESET_EMAILS_PER_HOUR`` emails an hour, on top of the per-IP
  throttles in ``settings.REST_FRAMEWORK``.
"""

import logging
import threading

from django.conf import settings
from django.core.cache import cache
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

logger = logging.getLogger('velora.password_reset')

GENERIC_MESSAGE = (
    "If that matches an account, we've emailed a link to reset the password. "
    'It can take a few minutes, so check your spam folder too.'
)
INVALID_LINK = 'This reset link has expired or was already used. Ask for a new one.'
RESET_EMAILS_PER_HOUR = 3


def encode_uid(pk):
    return urlsafe_base64_encode(force_bytes(pk))


def decode_uid(uid):
    try:
        return int(force_str(urlsafe_base64_decode(str(uid or ''))))
    except (TypeError, ValueError, OverflowError, UnicodeDecodeError):
        return None


def account_from_link(model, generator, uid, token):
    """The active account a reset link belongs to, or ``None`` if the link is not valid (any more)."""
    pk = decode_uid(uid)
    if pk is None or not token:
        return None
    account = model.objects.filter(pk=pk, is_active=True).first()
    if account is None or not generator.check_token(account, str(token)):
        return None
    return account


def link_minutes():
    return max(1, int(settings.PASSWORD_RESET_TIMEOUT) // 60)


def allow_email(kind, pk):
    """Rate-limit reset emails per account so nobody can flood an inbox."""
    key = f'velora:pwreset:{kind}:{pk}'
    if cache.add(key, 1, timeout=3600):
        return True
    try:
        return cache.incr(key) <= RESET_EMAILS_PER_HOUR
    except ValueError:  # expired between add and incr
        cache.add(key, 1, timeout=3600)
        return True


def send_reset_email(*, to, subject, body, business=None, for_customer=False):
    """Send a branded reset email through the email provider (Resend in production)."""
    from notifications.emails import render_email, text_footer_for
    from notifications.providers import get_provider

    html = render_email(subject=subject, body=body, business=business, for_customer=for_customer)
    text = f'{body}\n\n{text_footer_for(business, for_customer)}'
    from_name = getattr(settings, 'VELORA_EMAIL_FROM_NAME', 'Velora') or 'Velora'
    reply_to = business.business_email if for_customer and business and business.business_email else ''

    def deliver():
        try:
            get_provider('email').send_email(
                to=to, subject=subject, text=text, html=html, from_name=from_name, reply_to=reply_to,
            )
        except Exception:  # never surface delivery problems to the requester
            logger.exception('Password reset email to %s failed', to)

    if getattr(settings, 'VELORA_RESET_EMAIL_ASYNC', True):
        threading.Thread(target=deliver, name='velora-password-reset', daemon=True).start()
    else:
        deliver()
