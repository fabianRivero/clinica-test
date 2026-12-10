"""Shared Django admin bases.

The Django admin is the back-office surface of the project, and two rules
apply to every registration built on these bases:

1. **Branch scope.** A branch admin (``ADMIN_SUCURSAL``) only ever sees
   the rows of their own branch. The admin general and superusers see
   every branch, because that is the point of a back-office. The Django
   admin has no branch switcher, so the scope follows the branch assigned
   to the account.

2. **Append-only trails.** Audit trails can be browsed from the admin but
   never edited or deleted there: the writers own their lifecycle.
"""

from django.contrib import admin
from django.db.models import Q


class BranchScopedAdmin(admin.ModelAdmin):
    """Limit the rows to the branches the current admin may see.

    ``branch_scope`` holds the lookups that reach the branch of a row
    (``sucursal``, ``ticket__sucursal``, ``prospecto__sucursal_registro``,
    ...). An empty tuple means the model has no branch of its own and
    stays visible only to the admin general.
    """

    branch_scope = ()

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        user = request.user
        if user.is_superuser or getattr(user, "es_admin_principal", False):
            return queryset
        branch_id = getattr(user, "sucursal_id", None)
        if not branch_id or not self.branch_scope:
            return queryset.none()
        condition = Q()
        for lookup in self.branch_scope:
            condition |= Q(**{lookup: branch_id})
        return queryset.filter(condition)


class ReadOnlyAdmin(BranchScopedAdmin):
    """Append-only view: browsable, never editable from the admin."""

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields] + [
            f.name for f in self.model._meta.many_to_many
        ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
