"""The one place Velora talks to Safaricom's Daraja API (STK push and STK query).

Nothing here may log or return the consumer secret, the passkey or the generated
password. Errors carry Safaricom's error code and message only.

Retrying is deliberately narrow. Asking Safaricom for a token, or asking whether a
payment went through, can be repeated freely. Sending a push cannot: if the request
reached Safaricom and only the answer was lost, sending it again puts a second
prompt on the customer's phone. So a push is retried only when it provably never
left (the connection was refused) or Safaricom rejected the token; a timeout raises
``MpesaUnsure`` and the payment waits for its callback instead.
"""

import base64
import json
import logging
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('velora.billing')

NAIROBI = ZoneInfo('Africa/Nairobi')
TOKEN_CACHE_KEY = 'billing:mpesa:token'
# Daraja's answer to a status check while the customer is still looking at the prompt.
STILL_PROCESSING = '500.001.1001'
INVALID_TOKEN = '404.001.03'


class MpesaError(Exception):
    """Safaricom said no, or could not be reached. Nothing was charged."""

    def __init__(self, message, code=''):
        super().__init__(message)
        self.code = code


class MpesaUnsure(MpesaError):
    """The push may or may not have reached the phone (the answer timed out)."""


class MpesaNotConfigured(MpesaError):
    pass


def configured():
    return all([settings.MPESA_CONSUMER_KEY, settings.MPESA_CONSUMER_SECRET,
                settings.MPESA_PASSKEY, settings.MPESA_SHORT_CODE])


def _require_config():
    if not configured():
        raise MpesaNotConfigured('M-Pesa is not set up on this server.', 'not_configured')


def _http(method, path, payload=None, headers=None, timeout=None):
    """Return (status, parsed JSON body). Raises the urllib/socket error on no answer."""
    url = settings.MPESA_BASE_URL.rstrip('/') + path
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': 'velora-billing',
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout or settings.MPESA_TIMEOUT) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        body, status = exc.read(), exc.code
    try:
        parsed = json.loads(body or b'{}')
    except ValueError:
        parsed = {'errorMessage': (body or b'').decode(errors='replace')[:300]}
    return status, parsed if isinstance(parsed, dict) else {}


def _never_sent(exc):
    """True when the request certainly did not reach Safaricom (safe to resend)."""
    reason = getattr(exc, 'reason', exc)
    return isinstance(reason, (ConnectionRefusedError, socket.gaierror))


def access_token(force=False):
    """A bearer token, cached until a minute before Safaricom expires it."""
    _require_config()
    if not force:
        token = cache.get(TOKEN_CACHE_KEY)
        if token:
            return token
    credentials = base64.b64encode(
        f'{settings.MPESA_CONSUMER_KEY}:{settings.MPESA_CONSUMER_SECRET}'.encode()).decode()
    last_error = None
    for attempt in range(3):
        try:
            status, body = _http('GET', '/oauth/v1/generate?grant_type=client_credentials',
                                 headers={'Authorization': f'Basic {credentials}'})
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = MpesaError('Could not reach M-Pesa.', 'unreachable')
            logger.warning('M-Pesa token request failed (attempt %s): %s', attempt + 1, exc.__class__.__name__)
        else:
            token = body.get('access_token')
            if status == 200 and token:
                ttl = max(int(body.get('expires_in') or 3599) - 60, 60)
                cache.set(TOKEN_CACHE_KEY, token, ttl)
                return token
            last_error = MpesaError(body.get('errorMessage') or 'M-Pesa refused our credentials.',
                                    body.get('errorCode') or f'http_{status}')
            if status < 500:
                break
        time.sleep(0.5 * (attempt + 1))
    raise last_error


def _timestamp_and_password():
    timestamp = datetime.now(NAIROBI).strftime('%Y%m%d%H%M%S')
    raw = f'{settings.MPESA_SHORT_CODE}{settings.MPESA_PASSKEY}{timestamp}'
    return timestamp, base64.b64encode(raw.encode()).decode()


def _call(path, payload, retry_unsent=True):
    """POST with a bearer token, refreshing it once if Safaricom rejects it."""
    for attempt in range(2):
        headers = {'Authorization': f'Bearer {access_token(force=attempt > 0)}'}
        try:
            status, body = _http('POST', path, payload, headers=headers)
        except (urllib.error.URLError, OSError) as exc:
            if attempt == 0 and retry_unsent and _never_sent(exc):
                time.sleep(1)
                continue
            if isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(getattr(exc, 'reason', None), TimeoutError):
                raise MpesaUnsure('M-Pesa took too long to answer.', 'timeout') from exc
            raise MpesaError('Could not reach M-Pesa.', 'unreachable') from exc
        if (status == 401 or body.get('errorCode') == INVALID_TOKEN) and attempt == 0:
            cache.delete(TOKEN_CACHE_KEY)
            continue
        return status, body
    return status, body


def stk_push(*, phone, amount, callback_url, reference, description):
    """Put a "pay KES <amount>" prompt on ``phone``. Returns Safaricom's ids.

    Buy Goods tills sign with the store number (MPESA_SHORT_CODE) and are paid into
    the till (MPESA_TILL_NUMBER); a PayBill is both.
    """
    _require_config()
    timestamp, password = _timestamp_and_password()
    buy_goods = settings.MPESA_TRANSACTION_TYPE == 'CustomerBuyGoodsOnline'
    payload = {
        'BusinessShortCode': settings.MPESA_SHORT_CODE,
        'Password': password,
        'Timestamp': timestamp,
        'TransactionType': settings.MPESA_TRANSACTION_TYPE,
        'Amount': int(amount),
        'PartyA': phone,
        'PartyB': (settings.MPESA_TILL_NUMBER or settings.MPESA_SHORT_CODE) if buy_goods else settings.MPESA_SHORT_CODE,
        'PhoneNumber': phone,
        'CallBackURL': callback_url,
        'AccountReference': reference[:12].strip(),
        'TransactionDesc': description[:13].strip(),
    }
    status, body = _call('/mpesa/stkpush/v1/processrequest', payload)
    if status == 200 and str(body.get('ResponseCode')) == '0' and body.get('CheckoutRequestID'):
        return {
            'merchant_request_id': body.get('MerchantRequestID') or '',
            'checkout_request_id': body['CheckoutRequestID'],
        }
    code = body.get('errorCode') or str(body.get('ResponseCode') or f'http_{status}')
    message = body.get('errorMessage') or body.get('ResponseDescription') or 'M-Pesa did not accept the request.'
    logger.warning('STK push refused: %s %s', code, message)
    raise MpesaError(message, code)


def stk_query(checkout_request_id):
    """Ask Safaricom how a push ended.

    Returns ``None`` while the customer has not answered yet, else
    ``{'result_code': int, 'result_desc': str}``.
    """
    _require_config()
    timestamp, password = _timestamp_and_password()
    payload = {
        'BusinessShortCode': settings.MPESA_SHORT_CODE,
        'Password': password,
        'Timestamp': timestamp,
        'CheckoutRequestID': checkout_request_id,
    }
    status, body = _call('/mpesa/stkpushquery/v1/query', payload)
    if body.get('errorCode') == STILL_PROCESSING:
        return None
    if 'ResultCode' in body:
        try:
            code = int(body['ResultCode'])
        except (TypeError, ValueError):
            code = -1
        return {'result_code': code, 'result_desc': str(body.get('ResultDesc') or '')[:255]}
    raise MpesaError(body.get('errorMessage') or 'M-Pesa could not check this payment.',
                     body.get('errorCode') or f'http_{status}')
