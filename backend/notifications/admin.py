"""Django admin registration for the ``notifications`` app.

The app already ships a messaging module for the clinical team; this
registration is the back-office view over the same rows. Tickets are
scoped to the branch they belong to, and the notification trails are
append-only.
"""

from django.contrib import admin

from common.admin import BranchScopedAdmin, ReadOnlyAdmin
from notifications.models import (
    Notification,
    NotificationReadAudit,
    Ticket,
    TicketMessage,
)


@admin.register(Ticket)
class TicketAdmin(BranchScopedAdmin):
    """Support tickets, scoped to their branch."""

    branch_scope = ("sucursal",)
    list_display = (
        "id",
        "asunto",
        "sucursal",
        "estado",
        "creado_por",
        "created_at",
    )
    list_filter = ("estado", "sucursal")
    search_fields = ("asunto", "creado_por")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)


@admin.register(TicketMessage)
class TicketMessageAdmin(BranchScopedAdmin):
    """Messages of a ticket; the branch comes from the parent ticket."""

    branch_scope = ("ticket__sucursal",)
    list_display = ("id", "ticket", "autor", "estado", "created_at")
    list_filter = ("estado",)
    search_fields = ("contenido", "autor")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    """In-app notifications, browsable but never editable here."""

    branch_scope = ("branch", "recipient__sucursal")
    list_display = (
        "id",
        "title",
        "recipient",
        "branch",
        "type",
        "is_read",
        "created_at",
    )
    list_filter = ("type", "is_read")
    search_fields = ("title", "message")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)


@admin.register(NotificationReadAudit)
class NotificationReadAuditAdmin(ReadOnlyAdmin):
    """Read receipts of the notifications."""

    branch_scope = ("notification__branch",)
    list_display = ("id", "notification", "user", "read_at")
    search_fields = ("notification__title", "user__username")
    ordering = ("-read_at",)
