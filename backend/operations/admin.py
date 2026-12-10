from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from common.admin import BranchScopedAdmin, ReadOnlyAdmin
from operations.models import (
    AgendaExcepcionEspecialista,
    AgendaHabitualDia,
    AgendaHabitualEspecialista,
    BranchAdminAuditLog,
    CitaEspecialista,
    CitaMaquinaria,
    CitaMedica,
    CitaClienteLibre,
    CitaProspecto,
    DiaBloqueadoAgendaGlobal,
    EventoConfirmacionCita,
    Operacion,
    OperacionFoto,
    TabletKiosko,
)


@admin.register(Operacion)
class OperacionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "paciente",
        "servicio_config",
        "precio_total",
        "sesiones_totales",
        "estado",
        "fecha_inicio",
    )
    list_filter = ("estado", "servicio_config__tipo_servicio")
    search_fields = ("paciente__usuario__primer_nombre", "paciente__usuario__apellido_paterno")


@admin.register(CitaMedica)
class CitaMedicaAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "operacion",
        "sucursal",
        "fecha_hora",
        "estado",
        "verif_biometria",
        "fecha_confirmacion_biometrica",
    )
    list_filter = ("estado", "verif_biometria", "sucursal")
    search_fields = (
        "operacion__paciente__usuario__primer_nombre",
        "operacion__paciente__usuario__apellido_paterno",
    )


@admin.register(CitaClienteLibre)
class CitaClienteLibreAdmin(admin.ModelAdmin):
    list_display = ("id", "cliente", "servicio_config", "sucursal", "fecha_hora", "estado")
    list_filter = ("estado", "servicio_config", "sucursal")
    search_fields = (
        "cliente__usuario__primer_nombre",
        "cliente__usuario__apellido_paterno",
    )




@admin.register(AgendaExcepcionEspecialista)
class AgendaExcepcionEspecialistaAdmin(admin.ModelAdmin):
    list_display = ("id", "especialista", "fecha", "tipo_excepcion", "activo")
    list_filter = ("activo", "tipo_excepcion", "especialista")


@admin.register(DiaBloqueadoAgendaGlobal)
class DiaBloqueadoAgendaGlobalAdmin(admin.ModelAdmin):
    list_display = ("id", "fecha", "activo", "detalle")
    list_filter = ("activo",)


@admin.register(OperacionFoto)
class OperacionFotoAdmin(admin.ModelAdmin):
    list_display = ("id", "operacion", "kind", "uploaded_at")
    list_filter = ("kind",)
    search_fields = ("operacion__paciente__usuario__primer_nombre",)


for model in (
    AgendaHabitualDia,
):
    admin.site.register(model)


# ---------------------------------------------------------------------------
# Branch-scoped operational tables
# ---------------------------------------------------------------------------


class TabletKioskoForm(forms.ModelForm):
    """Write-only key field: the stored ``clave`` is a password hash and is
    never shown, and a new plaintext key is hashed on save.
    """

    clave_nueva = forms.CharField(
        required=False,
        label="Clave (nueva)",
        widget=forms.PasswordInput(render_value=False),
        help_text="Se guarda cifrada con hash. Dejala vacia para no cambiarla.",
    )

    class Meta:
        model = TabletKiosko
        exclude = ("clave",)

    def clean(self):
        cleaned = super().clean()
        if not self.instance.pk and not cleaned.get("clave_nueva"):
            raise ValidationError({"clave_nueva": "Define la clave del kiosco."})
        return cleaned


@admin.register(TabletKiosko)
class TabletKioskoAdmin(BranchScopedAdmin):
    """The tablet kiosks, scoped to their branch."""

    branch_scope = ("sucursal",)
    form = TabletKioskoForm
    list_display = ("codigo", "nombre", "sucursal", "activo", "ultimo_acceso")
    list_filter = ("activo", "sucursal")
    search_fields = ("codigo", "nombre")
    readonly_fields = ("ultimo_acceso",)

    def save_model(self, request, obj, form, change):
        raw = (form.cleaned_data.get("clave_nueva") or "").strip()
        if raw:
            obj.set_clave(raw)
        super().save_model(request, obj, form, change)


@admin.register(AgendaHabitualEspecialista)
class AgendaHabitualEspecialistaAdmin(BranchScopedAdmin):
    """The weekly schedule of the specialists, scoped to their branch."""

    branch_scope = ("sucursal",)
    list_display = (
        "id",
        "especialista",
        "sucursal",
        "fecha_inicio",
        "hora_inicio",
        "hora_fin",
        "activo",
    )
    list_filter = ("activo", "sucursal", "especialista")
    search_fields = (
        "especialista__usuario__primer_nombre",
        "especialista__usuario__apellido_paterno",
        "detalle",
    )
    ordering = ("sucursal", "especialista")


@admin.register(CitaProspecto)
class CitaProspectoAdmin(BranchScopedAdmin):
    """Appointments booked for a prospect, scoped to their branch."""

    branch_scope = ("sucursal",)
    list_display = ("id", "prospecto", "sucursal", "fecha_hora", "estado", "precio")
    list_filter = ("estado", "sucursal")
    search_fields = ("prospecto__primer_nombre", "prospecto__apellido_paterno")
    ordering = ("-fecha_hora",)


@admin.register(EventoConfirmacionCita)
class EventoConfirmacionCitaAdmin(BranchScopedAdmin):
    """Appointment confirmation events, including the tablet sync."""

    branch_scope = ("sucursal",)
    list_display = (
        "id",
        "cita",
        "sucursal",
        "metodo",
        "confirmado_en",
        "sync_status",
        "origin_mode",
    )
    list_filter = ("metodo", "sync_status", "sucursal", "origin_mode")
    search_fields = ("event_id", "device_id", "ip_origen")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)


@admin.register(CitaMaquinaria)
class CitaMaquinariaAdmin(BranchScopedAdmin):
    """The equipment reservations.

    These are the rows the conflict engine reads, so browsing them here
    answers "why is this machine already taken?".
    """

    branch_scope = ("cita__operacion__paciente__sucursal_origen",)
    list_display = ("id", "cita", "maquinaria", "cantidad", "planificada")
    list_filter = ("planificada", "maquinaria")
    search_fields = ("maquinaria__nombre",)
    ordering = ("-created_at",)


@admin.register(CitaEspecialista)
class CitaEspecialistaAdmin(BranchScopedAdmin):
    """The specialist reservations."""

    branch_scope = ("cita__operacion__paciente__sucursal_origen", "especialista__sucursal_base")
    list_display = ("id", "cita", "especialista", "planificada")
    list_filter = ("planificada", "especialista")
    search_fields = (
        "especialista__usuario__primer_nombre",
        "especialista__usuario__apellido_paterno",
    )
    ordering = ("-created_at",)


@admin.register(BranchAdminAuditLog)
class BranchAdminAuditLogAdmin(ReadOnlyAdmin):
    """Who assigned or moved a branch admin; append-only."""

    branch_scope = ("branch",)
    list_display = ("id", "created_at", "branch", "actor", "action", "detail")
    list_filter = ("action", "branch")
    search_fields = ("detail", "actor__username")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
