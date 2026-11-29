from django.urls import path

from . import views

urlpatterns = [
    path('session/', views.SessionView.as_view(), name='customer-session'),
    path('register/', views.RegisterView.as_view(), name='customer-register'),
    path('login/', views.LoginView.as_view(), name='customer-login'),
    path('logout/', views.LogoutView.as_view(), name='customer-logout'),
    path('google/finish/', views.GoogleFinishView.as_view(), name='customer-google-finish'),
    path('join/', views.JoinView.as_view(), name='customer-join'),
    path('password-reset/', views.PasswordResetRequestView.as_view(), name='customer-password-reset'),
    path('password-reset/validate/', views.PasswordResetValidateView.as_view(),
         name='customer-password-reset-validate'),
    path('password-reset/confirm/', views.PasswordResetConfirmView.as_view(),
         name='customer-password-reset-confirm'),
    path('bookings/', views.MyBookingsView.as_view(), name='customer-bookings'),
]
