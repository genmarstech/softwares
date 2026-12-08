from django.contrib import admin

from .models import ActivityLog, ErrorEvent, SupportTicket, TicketMessage


@admin.register(ErrorEvent)
class ErrorEventAdmin(admin.ModelAdmin):
    list_display = ('title', 'source', 'level', 'count', 'status', 'last_seen')
    list_filter = ('source', 'level', 'status')
    search_fields = ('title', 'culprit', 'message')


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor_label', 'action', 'summary', 'level', 'ip')
    list_filter = ('category', 'level')
    search_fields = ('summary', 'actor_label', 'business_label', 'ip')
    readonly_fields = [f.name for f in ActivityLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class TicketMessageInline(admin.TabularInline):
    model = TicketMessage
    extra = 0


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ('reference', 'subject', 'owner', 'category', 'status', 'priority', 'updated_at')
    list_filter = ('status', 'category', 'priority')
    search_fields = ('subject', 'owner__email')
    inlines = [TicketMessageInline]
