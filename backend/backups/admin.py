"""Read-only admin registration for the ``backups`` app.

The backup service owns the lifecycle of the dumps; the admin only shows
the audit trail of who did what.
"""

from django.contrib import admin

from common.admin import ReadOnlyAdmin
from backups.models import BackupAuditLog


@admin.register(BackupAuditLog)
class BackupAuditLogAdmin(ReadOnlyAdmin):
    """Who created, pruned or restored each dump."""

    list_display = (
        "id",
        "created_at",
        "action",
        "user",
        "filename",
        "ip_address",
    )
    list_filter = ("action",)
    search_fields = ("filename", "user__username", "ip_address")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
