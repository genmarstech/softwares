from django.urls import path

from .views import CheckoutView, TrialView, PaymentStatusView, PlansView, QuoteView, StkCallbackView, SubscriptionView

urlpatterns = [
    path('plans/', PlansView.as_view(), name='billing_plans'),
    path('subscription/', SubscriptionView.as_view(), name='billing_subscription'),
    path('quote/', QuoteView.as_view(), name='billing_quote'),
    path('trial/', TrialView.as_view(), name='billing_trial'),
    path('checkout/', CheckoutView.as_view(), name='billing_checkout'),
    path('payments/<int:pk>/', PaymentStatusView.as_view(), name='billing_payment'),
    # Daraja refuses callback URLs that contain words like "mpesa" or "query", hence "stk/hook".
    path('stk/hook/<str:secret>/', StkCallbackView.as_view(), name='mpesa_stk_callback'),
]
