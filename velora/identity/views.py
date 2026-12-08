import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404, HttpResponseRedirect
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import google, password_reset
from .serializers import PasswordResetConfirmSerializer, PasswordResetRequestSerializer, RegistrationSerializer

FirstUser = get_user_model()
logger = logging.getLogger('velora.google')


def user_payload(user):
    return {
        "id": user.id,
        "email": user.email,
        "name": getattr(user, "full_name", ""),
        "phone_number": getattr(user, "phone_number", ""),
        # Velora team members also get the admin console (/admin).
        "is_staff": bool(getattr(user, "is_staff", False)),
    }


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfTokenView(APIView):
    """Sets the ``csrftoken`` cookie and returns the token.

    The frontend calls this on start-up and keeps the token in memory, so every
    POST/PATCH/DELETE can send ``X-CSRFToken`` even when the cookie lives on a
    different origin and ``document.cookie`` cannot read it.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrfToken": get_token(request)})


class RegistrationView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegistrationSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.save()
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return Response(
                {
                    "message": "User Registered Successfully",
                    "authenticated": True,
                    "user": user_payload(user),
                    # login() rotates the CSRF token, so hand the new one back.
                    "csrfToken": get_token(request),
                },
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        email = (request.data.get("email") or "").strip().lower()
        password = request.data.get("password") or ""

        user = authenticate(request, username=email, password=password)

        if user is not None:
            login(request, user)
            return Response(
                {
                    "message": "Login successful.",
                    "authenticated": True,
                    "user": user_payload(user),
                    "csrfToken": get_token(request),
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {"message": "Invalid email or password.", "error": "Invalid email or password.", "authenticated": False},
            status=status.HTTP_400_BAD_REQUEST,
        )


@method_decorator(ensure_csrf_cookie, name="dispatch")
class getCurrentUser(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        user = request.user
        if not user.is_authenticated:
            return Response(
                {"authenticated": False, "user": None, "google_sign_in": google.enabled(),
                 "csrfToken": get_token(request)},
                status=status.HTTP_200_OK,
            )
        return Response(
            {"authenticated": True, "user": user_payload(user), "google_sign_in": google.enabled(),
             "csrfToken": get_token(request)},
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        return Response(
            {"message": "Logged out successfully.", "csrfToken": get_token(request)},
            status=status.HTTP_200_OK,
        )


# ------------------------------------------------------------------
# Forgot password
# ------------------------------------------------------------------

class PasswordResetRequestView(APIView):
    """POST ``{email}``: email a reset link if an owner account uses that address.

    The answer is the same either way, so this cannot be used to find out who has an account.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'password_reset'

    def post(self, request):
        s = PasswordResetRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        email = s.validated_data['email']
        user = FirstUser.objects.filter(email__iexact=email, is_active=True).first()
        # Owners who signed up with Google have no password yet; this is how they set one.
        if user is not None and password_reset.allow_email('owner', user.pk):
            send_owner_reset_email(user)
        return Response({'message': password_reset.GENERIC_MESSAGE}, status=status.HTTP_200_OK)


def owner_reset_link(user):
    uid = password_reset.encode_uid(user.pk)
    token = default_token_generator.make_token(user)
    return f'{settings.FRONTEND_URL}/reset-password?uid={uid}&token={token}'


def send_owner_reset_email(user):
    first_name = (user.full_name or '').split(' ')[0] or 'there'
    body = '\n'.join([
        f'Hi {first_name},',
        f'We received a request to reset the password for your Velora account ({user.email}).',
        f'Choose a new password: {owner_reset_link(user)}',
        f'This link works once and expires in {password_reset.link_minutes()} minutes.',
        "If you didn't ask for this, you can ignore this email. Your password stays the same.",
        '— The Velora team',
    ])
    password_reset.send_reset_email(to=user.email, subject='Reset your Velora password', body=body)


class PasswordResetValidateView(APIView):
    """POST ``{uid, token}``: is this reset link still good? Lets the page say so before the form."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'password_reset_confirm'

    def post(self, request):
        user = password_reset.account_from_link(
            FirstUser, default_token_generator, request.data.get('uid'), request.data.get('token'))
        if user is None:
            return Response({'valid': False, 'detail': password_reset.INVALID_LINK},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({'valid': True, 'email': user.email})


class PasswordResetConfirmView(APIView):
    """POST ``{uid, token, password}``: set the new password and log the owner in.

    Changing the password signs out every other session of this account.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'password_reset_confirm'

    def post(self, request):
        s = PasswordResetConfirmSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        user = password_reset.account_from_link(FirstUser, default_token_generator, data['uid'], data['token'])
        if user is None:
            return Response({'detail': password_reset.INVALID_LINK, 'code': 'invalid_link'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(data['password'], user=user)
        except DjangoValidationError as exc:
            return Response({'password': list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(data['password'])
        user.save(update_fields=['password', 'updated_at'])
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return Response({
            'message': 'Your password has been changed.',
            'authenticated': True,
            'user': user_payload(user),
            'csrfToken': get_token(request),
        })


# ------------------------------------------------------------------
# Sign in with Google (business owners and customers)
#
# The browser is sent to start/ and comes back to callback/, both on the API's
# own address. That is deliberate: the session cookie belongs to the API host,
# so the callback must be served there for the sign-in to stick. Afterwards the
# person is sent on to the frontend, which reads the session as usual.
# ------------------------------------------------------------------

def _safe_next(value, default):
    """Only paths on our own frontend, never another site (an open redirect)."""
    value = str(value or '')
    if not value.startswith('/') or value.startswith('//') or '\\' in value or any(c in value for c in '\r\n'):
        return default
    return value


def _frontend(path, **params):
    if params:
        path = f'{path}{"&" if "?" in path else "?"}{urlencode(params)}'
    return HttpResponseRedirect(f'{settings.FRONTEND_URL}{path}')


def _redirect_uri(request):
    return settings.GOOGLE_REDIRECT_URI or request.build_absolute_uri(reverse('google_callback'))


class GoogleStartView(APIView):
    """GET ``?as=owner|customer&business=<slug>&next=<path>``: send the browser to Google.

    ``business`` is required for customers (Google sign-in joins them to that business).
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'google_auth'

    def get(self, request):
        if not google.enabled():
            raise Http404
        role = request.query_params.get('as') or 'owner'
        if role == 'customer':
            from bookings.models import Business

            slug = (request.query_params.get('business') or '').strip().lower()
            business = Business.objects.filter(slug=slug).first() if slug else None
            if business is None:
                return _frontend('/', google_error='failed')
            context = {'role': 'customer', 'business': business.slug,
                       'next': _safe_next(request.query_params.get('next'), f'/book/{business.slug}')}
        else:
            context = {'role': 'owner', 'next': _safe_next(request.query_params.get('next'), '/businesses')}
        return HttpResponseRedirect(google.begin(request.session, _redirect_uri(request), context))


class GoogleCallbackView(APIView):
    """GET: Google sends the browser back here with ``code`` and ``state``.

    Owners are matched by email (unique and now proved by Google); an unknown email
    creates an account with no password, which lands on business set-up like any
    new sign-up. Customers go through ``customers.services.start_google_sign_in``.
    Refusals go back to the frontend as ``?google_error=<code>``: cancelled, expired,
    unverified, inactive or failed.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'google_auth'

    def get(self, request):
        if not google.enabled():
            raise Http404
        attempt = None
        try:
            attempt = google.pop_attempt(request.session, request.query_params.get('state'))
            if request.query_params.get('error'):
                # access_denied when they press Cancel on Google's screen.
                raise google.GoogleError('cancelled', request.query_params.get('error'))
            identity = google.identity_from_code(request.query_params.get('code') or '', attempt)
            if attempt['role'] == 'customer':
                return self.customer(request, identity, attempt)
            return self.owner(request, identity, attempt)
        except google.GoogleError as exc:
            attempt = attempt or exc.attempt or {}
            logger.info('Google sign-in refused (%s): %s', exc.code, exc)
            if attempt.get('role') == 'customer':
                return _frontend(attempt['next'], google_error=exc.code)
            return _frontend('/login', google_error=exc.code)

    def owner(self, request, identity, attempt):
        user = FirstUser.objects.filter(email__iexact=identity['email']).first()
        if user is None:
            user = FirstUser.objects.create_user(
                identity['email'], None, full_name=identity['name'] or identity['email'].split('@')[0])
        elif not user.is_active:
            raise google.GoogleError('inactive', 'owner account is inactive', attempt)
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return _frontend(attempt['next'])

    def customer(self, request, identity, attempt):
        from bookings.views import public_business
        from customers import services as customer_services

        try:
            business = public_business(attempt['business'])
        except Http404:
            raise google.GoogleError('failed', 'business gone', attempt)
        try:
            account = customer_services.start_google_sign_in(request, identity, business)
        except customer_services.GoogleSignInError as exc:
            raise google.GoogleError(exc.code, exc.message, attempt)
        if account is None:
            return _frontend(attempt['next'], google='finish')
        return _frontend(attempt['next'])
