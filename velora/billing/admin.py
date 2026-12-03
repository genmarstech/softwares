from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from . import services
from .models import EarlyAccessInvite, FirstMonthOffer, MpesaCallback, MpesaPayment, Subscription


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    """Owners' plans. To give someone early access (every feature, nothing to pay),
    tick "Early access" and, if it should end, set "Early access until"; or select
    owners in the list and use the actions."""

    list_display = ('owner', 'plan', 'paid_until', 'early_access_column', 'first_month_offer_used', 'updated_at')
    list_filter = ('early_access', 'plan', 'first_month_offer_used')
    search_fields = ('owner__email', 'owner__full_name')
    autocomplete_fields = ('owner',)
    readonly_fields = ('early_access_since', 'created_at', 'updated_at')
    fieldsets = (
        (None, {'fields': ('owner', 'plan', 'paid_until', 'trial_until', 'first_month_offer_used')}),
        ('Early access', {
            'description': 'Every feature without paying, labelled "Early access" in their workspace.',
            'fields': ('early_access', 'early_access_until', 'early_access_invite', 'early_access_since'),
        }),
        (None, {'fields': ('created_at', 'updated_at')}),
    )
    actions = ('give_early_access', 'give_early_access_90_days', 'remove_early_access')

    @admin.display(description='Early access', boolean=False)
    def early_access_column(self, obj):
        if not obj.early_access:
            return '-'
        if not obj.on_early_access():
            return 'Ended'
        if obj.early_access_until:
            return f'Until {timezone.localtime(obj.early_access_until):%d %b %Y}'
        return 'Yes, no end date'

    def save_model(self, request, obj, form, change):
        if obj.early_access and not obj.early_access_since:
            obj.early_access_since = timezone.now()
        super().save_model(request, obj, form, change)

    @admin.action(description='Give early access (no end date)')
    def give_early_access(self, request, queryset):
        for sub in queryset:
            services.grant_early_access(sub.owner, until=None)
        self.message_user(request, f'{queryset.count()} owner(s) now have early access.', messages.SUCCESS)

    @admin.action(description='Give early access for 90 days')
    def give_early_access_90_days(self, request, queryset):
        until = timezone.now() + timezone.timedelta(days=90)
        for sub in queryset:
            services.grant_early_access(sub.owner, until=until)
        self.message_user(request, f'{queryset.count()} owner(s) have early access for 90 days.', messages.SUCCESS)

    @admin.action(description='Remove early access')
    def remove_early_access(self, request, queryset):
        count = queryset.update(early_access=False, updated_at=timezone.now())
        self.message_user(request, f'Early access removed from {count} owner(s).', messages.SUCCESS)


@admin.register(EarlyAccessInvite)
class EarlyAccessInviteAdmin(admin.ModelAdmin):
    """Sign-up links for early access. Add one, then copy its link from the list."""

    list_display = ('label', 'link', 'status', 'used', 'expires_at', 'access_length', 'created_at')
    list_filter = ('revoked',)
    search_fields = ('label', 'code')
    readonly_fields = ('link', 'uses', 'created_by', 'created_at')
    fields = ('label', 'code', 'link', 'expires_at', 'max_uses', 'uses', 'access_days', 'revoked',
              'created_by', 'created_at')
    actions = ('revoke',)

    @admin.display(description='Link')
    def link(self, obj):
        if not obj.pk:
            return 'Shown after you save.'
        return format_html('<a href="{0}" target="_blank" rel="noopener">{0}</a>', obj.url)

    @admin.display(description='Status')
    def status(self, obj):
        return {'revoked': 'Switched off', 'expired': 'Expired', 'used_up': 'Used up'}.get(obj.problem(), 'Working')

    @admin.display(description='Used')
    def used(self, obj):
        return f'{obj.uses} / {obj.max_uses}' if obj.max_uses is not None else str(obj.uses)

    @admin.display(description='Early access lasts')
    def access_length(self, obj):
        return f'{obj.access_days} days' if obj.access_days else 'No end date'

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='Switch off the selected links')
    def revoke(self, request, queryset):
        count = queryset.update(revoked=True)
        self.message_user(request, f'{count} link(s) switched off.', messages.SUCCESS)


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
