"""Keep the current request at hand for the activity log, and record requests Velora turned down."""

import json

from . import context, errors

# Answers worth a look: the user tried something and Velora said no.
TRACKED_STATUSES = {400, 402, 403, 404, 405, 409, 413, 415, 422, 429}
SKIP_PREFIXES = ('/ops/errors/report/', '/static/', '/media/', '/admin/jsi18n/')


def _summary(response):
    data = getattr(response, 'data', None)
    if data is None:
        return ''
    try:
        text = data if isinstance(data, str) else json.dumps(data, default=str, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        text = str(data)
    return text[:600]


class TraceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = context.set_request(request)
        try:
            response = self.get_response(request)
            try:
                self._track_rejection(request, response)
            except Exception:  # noqa: BLE001
                pass
            return response
        finally:
            context.reset(token)

    def _track_rejection(self, request, response):
        status = response.status_code
        if status not in TRACKED_STATUSES or request.path.startswith(SKIP_PREFIXES):
            return
        match = getattr(request, 'resolver_match', None)
        if match is None:
            return  # unknown URLs are bots and scanners, not users
        route = '/' + (match.route or request.path.lstrip('/'))
        detail = _summary(response)
        errors.record(
            source='api', level='warning',
            title=f'{status} on {request.method} {route}',
            message=detail, culprit=route, request=request, status_code=status,
            key=('api', status, request.method, route),
        )
        if status == 429:
            from .audit import log

            log('security.throttled', f'Too many requests to {route}', category='security', level='warning',
                request=request)
