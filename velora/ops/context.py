"""The request being served, so signals and log handlers can say who did something and from where."""

import contextvars

_request = contextvars.ContextVar('velora_ops_request', default=None)


def set_request(request):
    return _request.set(request)


def reset(token):
    _request.reset(token)


def current_request():
    return _request.get()


def client_ip(request):
    if request is None:
        return None
    # Behind Cloudflare Tunnel + nginx the real address is in these headers.
    for header in ('HTTP_CF_CONNECTING_IP', 'HTTP_X_REAL_IP'):
        value = request.META.get(header, '').strip()
        if value:
            return value[:45]
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()[:45] or None
    return (request.META.get('REMOTE_ADDR') or None)


def user_agent(request):
    if request is None:
        return ''
    return (request.META.get('HTTP_USER_AGENT') or '')[:300]


def request_user(request):
    """The signed-in account, without forcing a session lookup that could itself fail."""
    if request is None:
        return None
    user = getattr(request, 'user', None)
    try:
        if user is not None and user.is_authenticated:
            return user
    except Exception:  # noqa: BLE001
        return None
    return None
