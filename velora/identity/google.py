"""Sign in with Google: the protocol half, shared by business owners and customers.

This module talks to Google and nothing else. It never looks up or creates an
account; ``identity.views`` (owners) and ``customers.services`` (customers)
decide what a Google identity is allowed to become.

How it stays safe:

- It is the server-side authorization-code flow. The browser only ever carries
  a one-time ``code``; the API swaps it for tokens with the client secret, so
  nothing a browser sends is trusted as an identity.
- ``state`` (in the session) ties the callback to the browser that started it,
  and PKCE ties the code to it as well, so a code stolen from a URL is useless.
- The ID token's signature is not checked because it comes straight from
  Google's token endpoint over TLS, in answer to our own client secret: the
  transport authenticates it. That argument only holds for tokens fetched here.
  Never feed this module an ``id_token`` that came from a browser (for example
  from the Google Identity Services button); that would let anyone become anyone.
- ``email_verified`` must be true, or a Google account claiming someone else's
  address would be enough to sign in as them.

Empty ``GOOGLE_CLIENT_ID`` / ``GOOGLE_CLIENT_SECRET`` mean the feature is off:
the endpoints 404 and the frontend does not show the button.
"""

import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger('velora.google')

AUTHORIZE_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
ISSUERS = {'https://accounts.google.com', 'accounts.google.com'}
STATE_SESSION_KEY = '_velora_google_state'
# How long someone has to finish on Google's screen before the attempt expires.
STATE_MAX_AGE = 10 * 60


class GoogleError(Exception):
    """A refusal. ``code`` goes back to the frontend as ``?google_error=<code>``."""

    def __init__(self, code, reason='', attempt=None):
        super().__init__(reason or code)
        self.code = code
        # The attempt it happened in, when known, so the callback can send the person back.
        self.attempt = attempt


def enabled():
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def begin(session, redirect_uri, context):
    """Remember this attempt in the session and return the Google URL to send the browser to.

    ``context`` is what the callback needs afterwards (who is signing in, where to go next).
    A newer attempt in the same browser replaces an older one.
    """
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    session[STATE_SESSION_KEY] = {
        'state': state,
        'verifier': verifier,
        'redirect_uri': redirect_uri,
        'at': int(time.time()),
        **context,
    }
    params = {
        'client_id': settings.GOOGLE_CLIENT_ID,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'code_challenge': _b64url(hashlib.sha256(verifier.encode('ascii')).digest()),
        'code_challenge_method': 'S256',
        # Always show the account chooser, so a shared computer does not silently
        # sign in as whoever used Google on it last.
        'prompt': 'select_account',
    }
    return f'{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}'


def pop_attempt(session, state):
    """The attempt this callback belongs to, removed from the session (it is single-use)."""
    attempt = session.pop(STATE_SESSION_KEY, None)
    if not attempt:
        raise GoogleError('expired', 'no attempt in this session')
    if not state or not secrets.compare_digest(str(attempt.get('state', '')), str(state)):
        raise GoogleError('expired', 'state mismatched', attempt)
    if time.time() - attempt.get('at', 0) > STATE_MAX_AGE:
        raise GoogleError('expired', 'state too old', attempt)
    return attempt


def _post_form(url, data):
    body = urllib.parse.urlencode(data).encode('ascii')
    request = urllib.request.Request(url, data=body, headers={
        'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json',
    })
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode('utf-8'))


def _claims(id_token):
    try:
        payload = id_token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload.encode('ascii')))
    except (AttributeError, IndexError, ValueError):
        raise GoogleError('failed', 'unreadable id_token')


def identity_from_code(code, attempt):
    """Swap the callback's ``code`` for the person's verified Google identity.

    Returns ``{'sub', 'email', 'name'}``. Raises ``GoogleError`` for anything else.
    """
    try:
        tokens = _post_form(TOKEN_URL, {
            'code': code,
            'client_id': settings.GOOGLE_CLIENT_ID,
            'client_secret': settings.GOOGLE_CLIENT_SECRET,
            'redirect_uri': attempt['redirect_uri'],
            'grant_type': 'authorization_code',
            'code_verifier': attempt['verifier'],
        })
    except urllib.error.HTTPError as exc:
        # Google's error body names the problem (e.g. redirect_uri_mismatch) and holds no secret.
        logger.warning('Google token exchange refused: %s %s', exc.code, exc.read()[:300])
        raise GoogleError('failed', 'token exchange refused')
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning('Google token exchange failed: %s', exc)
        raise GoogleError('failed', 'token exchange failed')

    claims = _claims(tokens.get('id_token'))
    if claims.get('iss') not in ISSUERS or claims.get('aud') != settings.GOOGLE_CLIENT_ID:
        raise GoogleError('failed', 'id_token not for this app')
    if int(claims.get('exp', 0)) < time.time():
        raise GoogleError('failed', 'id_token expired')
    email = (claims.get('email') or '').strip().lower()
    if not email or claims.get('email_verified') is not True:
        raise GoogleError('unverified', 'email not verified by Google')
    return {
        'sub': str(claims.get('sub') or ''),
        'email': email,
        'name': ' '.join(str(claims.get('name') or '').split()),
    }
