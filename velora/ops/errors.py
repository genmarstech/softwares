"""Record errors in Velora's own database, grouped so one bug is one row with a count."""

import hashlib
import logging
import re
import threading
import traceback

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import context

KEEP_OCCURRENCES = 50
_guard = threading.local()

# Numbers, ids and hex in messages and URLs would split one bug into many rows.
_VARIABLE = re.compile(r'\b(0x[0-9a-f]+|[0-9a-f]{8}-[0-9a-f-]{27,}|\d+)\b', re.I)


def normalise(text):
    return _VARIABLE.sub('#', text or '')[:500]


def fingerprint(*parts):
    raw = '|'.join(normalise(str(p)) for p in parts)
    return hashlib.sha256(raw.encode('utf-8', 'ignore')).hexdigest()


def _business_for(request, explicit=None):
    if explicit is not None:
        return explicit
    from business.models import Business

    raw = None
    if request is not None:
        raw = request.GET.get('business') or request.GET.get('business_id')
    if raw and str(raw).isdigit():
        return Business.objects.filter(pk=int(raw)).first()
    return None


def record(*, source, title, message='', culprit='', stack='', level='error', request=None, url='', method='',
           status_code=None, release='', extra=None, user=None, business=None, key=None):
    """Save one occurrence. Never raises: error tracking must not cause errors of its own."""
    from .models import ErrorEvent, ErrorOccurrence

    if getattr(_guard, 'active', False):
        return None
    _guard.active = True
    try:
        now = timezone.now()
        fp = fingerprint(*(key or (source, title, culprit)))
        title = (title or 'Unknown error')[:255]
        with transaction.atomic():
            event, created = ErrorEvent.objects.select_for_update().get_or_create(
                fingerprint=fp,
                defaults={
                    'source': source, 'level': level, 'title': title, 'message': (message or '')[:5000],
                    'culprit': (culprit or '')[:255], 'stack': (stack or '')[:20000], 'count': 1,
                    'first_seen': now, 'last_seen': now,
                },
            )
            if not created:
                updates = {'count': F('count') + 1, 'last_seen': now, 'message': (message or event.message)[:5000]}
                if stack:
                    updates['stack'] = stack[:20000]
                if event.status == ErrorEvent.Status.RESOLVED:
                    # It came back: open it again so the team sees it.
                    updates.update(status=ErrorEvent.Status.OPEN, regressed=True, resolved_at=None)
                ErrorEvent.objects.filter(pk=event.pk).update(**updates)
            if request is not None and not url:
                # A server-side error: where it happened is this request.
                url = request.get_full_path()[:500]
                method = method or request.method
            ErrorOccurrence.objects.create(
                error=event,
                user=user or context.request_user(request),
                business=_business_for(request, business),
                url=(url or '')[:500],
                method=(method or '')[:10],
                status_code=status_code,
                message=(message or '')[:2000],
                ip=context.client_ip(request),
                user_agent=context.user_agent(request),
                release=(release or '')[:40],
                context=extra or {},
            )
            stale = list(event.occurrences.order_by('-created_at').values_list('pk', flat=True)[KEEP_OCCURRENCES:])
            if stale:
                ErrorOccurrence.objects.filter(pk__in=stale).delete()
        return event
    except Exception:  # noqa: BLE001 - the database may be the thing that is broken
        return None
    finally:
        _guard.active = False


class DatabaseErrorHandler(logging.Handler):
    """Logging handler: every ERROR logged anywhere in Velora lands in the admin console.

    Django logs unhandled view exceptions on ``django.request`` with the request attached,
    and background work (notifications, M-Pesa, bots) logs failures with ``logger.exception``.
    """

    def emit(self, log_record):
        if getattr(_guard, 'active', False):
            return
        try:
            request = getattr(log_record, 'request', None)
            if not hasattr(request, 'META'):
                request = None
            request = request or context.current_request()
            exc = log_record.exc_info
            stack = ''
            if exc and exc[0] is not None:
                title = f'{exc[0].__name__}: {exc[1]}'
                stack = ''.join(traceback.format_exception(*exc))
                frames = traceback.extract_tb(exc[2])
                where = next((f for f in reversed(frames) if '/site-packages/' not in f.filename), frames[-1] if frames else None)
                culprit = f'{where.filename.rsplit("/velora/", 1)[-1]}:{where.lineno} in {where.name}' if where else log_record.name
                key = ('backend', exc[0].__name__, culprit)
            else:
                title = log_record.getMessage()
                culprit = f'{log_record.pathname.rsplit("/velora/", 1)[-1]}:{log_record.lineno}'
                key = ('backend', log_record.getMessage(), culprit)
            in_request = request is not None and log_record.name.startswith('django.request')
            source = 'backend' if (in_request or request is not None) else 'job'
            message = log_record.getMessage()
            route = getattr(getattr(request, 'resolver_match', None), 'route', '') if request is not None else ''
            if in_request and route:
                culprit = f'/{route} · {culprit}'
            record(
                source=source, title=title, message=message, culprit=culprit, stack=stack,
                request=request, status_code=getattr(log_record, 'status_code', None),
                extra={'logger': log_record.name}, key=key,
            )
        except Exception:  # noqa: BLE001
            pass
