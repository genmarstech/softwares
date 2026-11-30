from django.contrib import admin

from .models import FirstMonthOffer, MpesaCallback, MpesaPayment, Subscription


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ('owner', 'plan', 'paid_until', 'first_month_offer_used', 'updated_at')
    list_filter = ('plan', 'first_month_offer_used')
    search_fields = ('owner__email', 'owner__full_name')


@admin.register(MpesaPayment)
class MpesaPaymentAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'owner', 'plan', 'amount', 'phone', 'status', 'receipt_number', 'applied')
    list_filter = ('status', 'plan', 'is_first_month_offer')
    search_fields = ('owner__email', 'phone', 'receipt_number', 'checkout_request_id')
    readonly_fields = [f.name for f in MpesaPayment._meta.fields]


@admin.register(MpesaCallback)
class MpesaCallbackAdmin(admin.ModelAdmin):
    list_display = ('received_at', 'checkout_request_id', 'result_code', 'payment')
    search_fields = ('checkout_request_id',)
    readonly_fields = ('checkout_request_id', 'result_code', 'payload', 'payment', 'received_at')


@admin.register(FirstMonthOffer)
class FirstMonthOfferAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'email', 'phone', 'owner')
    search_fields = ('email', 'phone')
