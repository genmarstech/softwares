from django.contrib import admin

from .models import OwnerReleaseState, ReleaseEmail


@admin.register(OwnerReleaseState)
class OwnerReleaseStateAdmin(admin.ModelAdmin):
    list_display = ('owner', 'seen_version', 'product_emails', 'updated_at')
    list_filter = ('seen_version', 'product_emails')
    search_fields = ('owner__email', 'owner__full_name')


@admin.register(ReleaseEmail)
class ReleaseEmailAdmin(admin.ModelAdmin):
    list_display = ('sent_at', 'version', 'to_address', 'owner', 'provider_id')
    list_filter = ('version',)
    search_fields = ('to_address', 'owner__email')
    readonly_fields = ('owner', 'version', 'to_address', 'provider_id', 'sent_at')
