from django.urls import path

from .views import EmailPreferencesView, ReleasesView, WhatsNewView

urlpatterns = [
    path('', ReleasesView.as_view(), name='releases'),
    path('whats-new/', WhatsNewView.as_view(), name='releases_whats_new'),
    path('email-preferences/<str:token>/', EmailPreferencesView.as_view(), name='releases_email_preferences'),
]
