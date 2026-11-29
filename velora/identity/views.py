from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import password_reset
from .serializers import PasswordResetConfirmSerializer, PasswordResetRequestSerializer, RegistrationSerializer

FirstUser = get_user_model()


def user_payload(user):
    return {
        "id": user.id,
        "email": user.email,
        "name": getattr(user, "full_name", ""),
        "phone_number": getattr(user, "phone_number", ""),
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
                {"authenticated": False, "user": None, "csrfToken": get_token(request)},
                status=status.HTTP_200_OK,
            )
        return Response(
            {"authenticated": True, "user": user_payload(user), "csrfToken": get_token(request)},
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
        if user is not None and user.has_usable_password() and password_reset.allow_email('owner', user.pk):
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
