from django.urls import path

from .onboarding import OnboardingFinishView, OnboardingProgressView
from .views import (
    CsrfTokenView, GoogleCallbackView, GoogleStartView, LoginView, LogoutView, PasswordResetConfirmView, PasswordResetRequestView,
    PasswordResetValidateView, RegistrationView, getCurrentUser,
)

urlpatterns = [
    path('api/auth/csrf/', CsrfTokenView.as_view(), name='csrf_token'),
    path('api/auth/register/', RegistrationView.as_view(), name='Registration_First_Users'),
    path('api/auth/login/', LoginView.as_view(), name='Login_First_Users'),
    path('api/auth/logout/', LogoutView.as_view(), name='Logout_first_users'),
    path('api/onboarding/', OnboardingProgressView.as_view(), name='onboarding_progress'),
    path('api/onboarding/finish/', OnboardingFinishView.as_view(), name='onboarding_finish'),
    path('api/auth/me/', getCurrentUser.as_view(), name='current_user'),
    path('api/auth/password-reset/', PasswordResetRequestView.as_view(), name='password_reset_request'),
    path('api/auth/password-reset/validate/', PasswordResetValidateView.as_view(), name='password_reset_validate'),
    path('api/auth/password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password_reset_confirm'),
    path('api/auth/google/start/', GoogleStartView.as_view(), name='google_start'),
    path('api/auth/google/callback/', GoogleCallbackView.as_view(), name='google_callback'),
]
