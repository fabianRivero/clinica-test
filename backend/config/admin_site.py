"""The project's Django admin site.

Same site as ``admin.site`` (so every ``@admin.register`` keeps working),
but with the login throttled like the API login surfaces: five failed
attempts, then a five minute cool down.

The throttle lives in the admin authentication form, which is the exact
place where Django decides that the credentials were wrong. On failure the
error shown to the user says how many attempts are left.
"""

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from common.login_throttle import (
    attempt_state,
    blocked_text,
    clear_attempts,
    client_ip,
    register_failure,
    remaining_text,
)

LOGIN_SCOPE = "django-admin"


class ThrottledAdminAuthenticationForm(AdminAuthenticationForm):
    """Admin login form that counts the failed attempts."""

    scope = LOGIN_SCOPE

    def _identifier(self) -> str:
        return (self.data.get("username") or "").strip()

    def clean(self):
        identifier = self._identifier()
        ip = client_ip(self.request)

        state = attempt_state(self.scope, identifier, ip)
        if not state.allowed:
            raise ValidationError(blocked_text(state), code="invalid_login")

        try:
            return super().clean()
        except ValidationError as exc:
            state = register_failure(self.scope, identifier, ip)
            messages = list(exc.messages)
            if messages:
                messages[0] = f"{messages[0]} {remaining_text(state)}"
            raise ValidationError(messages, code="invalid_login")

    def confirm_login_allowed(self, user):
        # Only reached when the credentials were correct.
        super().confirm_login_allowed(user)
        clear_attempts(self.scope, self._identifier(), client_ip(self.request))


class ClinicAdminSite(admin.AdminSite):
    """Admin site with a throttled login."""

    login_form = ThrottledAdminAuthenticationForm
    site_header = "Clinica Estetica - Administracion"
    site_title = "Administracion"
    index_title = "Administracion"
