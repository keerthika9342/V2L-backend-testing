from django.contrib import admin
from .models import Ticket, TicketMemberRequest, TicketExtensionRequest, TicketWithdrawalRequest

@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ('title', 'status', 'raiser_role', 'raised_by', 'assigned_member', 'created_at')
    list_filter = ('status', 'raiser_role', 'service__department')
    search_fields = ('title', 'raised_by__full_name')

admin.site.register(TicketMemberRequest)
admin.site.register(TicketExtensionRequest)
admin.site.register(TicketWithdrawalRequest)
