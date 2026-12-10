"""Read-only admin registration for the ``biometric`` app.

Only the attempt trail is exposed. ``AgentToken`` is deliberately NOT
registered: it stores the agent bearer token (SHA-256 digest plus a
Fernet-encrypted copy that ``decrypt_raw_token()`` turns back into
plaintext), so exposing it in the admin would hand the credential to any
staff member with the matching permission.
"""

from django.contrib import admin

from common.admin import ReadOnlyAdmin
from biometric.models import BiometricAttempt


@admin.register(BiometricAttempt)
class BiometricAttemptAdmin(ReadOnlyAdmin):
    """Every capture/match attempt; browsable, never editable."""

    branch_scope = (
        "cita__operacion__paciente__sucursal_origen",
        "cliente__sucursal_origen",
        "prospecto__sucursal_registro",
    )
    list_display = (
        "id",
        "created_at",
        "operation",
        "success",
        "score",
        "failure_reason",
        "cita",
        "cliente",
    )
    list_filter = ("operation", "success")
    search_fields = ("failure_reason", "agent_pc")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
