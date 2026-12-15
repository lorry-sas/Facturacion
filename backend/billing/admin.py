from django.contrib import admin

from .models import BillingEvent, Client, Preliquidation


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ["name", "tax_id", "status", "scheme", "km_source", "start_date", "updated_at"]
    list_filter = ["status", "scheme", "km_source"]
    search_fields = ["name", "tax_id"]


@admin.register(Preliquidation)
class PreliquidationAdmin(admin.ModelAdmin):
    list_display = ["client", "period", "source", "status", "approved_by", "approved_at"]
    list_filter = ["status", "period"]
    readonly_fields = ["summary", "load"]


@admin.register(BillingEvent)
class BillingEventAdmin(admin.ModelAdmin):
    list_display = ["created_at", "client", "action", "message", "user"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
