from django.contrib import admin

from common.admin import BranchScopedAdmin
from customers.models import (
    Cliente,
    HuellaBiometricaCliente,
    Prospecto,
    ProspectoConversionBorrador,
    ProspectoConversionBorradorDocumento,
)


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ("id", "usuario", "estado_cliente", "origen", "telefono")
    list_filter = ("estado_cliente", "origen")
    search_fields = (
        "usuario__username",
        "usuario__primer_nombre",
        "usuario__apellido_paterno",
        "telefono",
        "ci",
    )


@admin.register(HuellaBiometricaCliente)
class HuellaBiometricaClienteAdmin(admin.ModelAdmin):
    list_display = (
        "cliente",
        "proveedor",
        "device_serial",
        "calidad_captura",
        "consentimiento_aceptado",
        "activo",
        "fecha_registro",
    )
    list_filter = ("proveedor", "activo", "consentimiento_aceptado")
    search_fields = (
        "cliente__usuario__username",
        "cliente__usuario__primer_nombre",
        "cliente__usuario__apellido_paterno",
        "device_serial",
    )
    readonly_fields = ("created_at", "updated_at", "fecha_registro")


@admin.register(Prospecto)
class ProspectoAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "primer_nombre",
        "segundo_nombre",
        "apellido_paterno",
        "apellido_materno",
        "telefono",
        "estado",
        "registrado_por",
        "fecha_conversion",
    )
    list_filter = ("estado",)
    search_fields = ("primer_nombre", "segundo_nombre", "apellido_paterno", "apellido_materno", "telefono")


@admin.register(ProspectoConversionBorrador)
class ProspectoConversionBorradorAdmin(BranchScopedAdmin):
    """The conversion wizard draft, scoped to the branch of the prospect."""

    branch_scope = ("prospecto__sucursal_registro", "cliente__sucursal_origen")
    list_display = (
        "id",
        "prospecto",
        "cliente",
        "paso_actual",
        "paso_usuario_completado",
        "paso_operacion_completado",
        "paso_ficha_completado",
        "paso_biometria_completado",
        "created_at",
    )
    list_filter = ("paso_actual",)
    search_fields = ("prospecto__primer_nombre", "prospecto__apellido_paterno")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)


@admin.register(ProspectoConversionBorradorDocumento)
class ProspectoConversionBorradorDocumentoAdmin(BranchScopedAdmin):
    """The documents attached to a conversion draft."""

    branch_scope = (
        "borrador__prospecto__sucursal_registro",
        "borrador__cliente__sucursal_origen",
    )
    list_display = ("id", "borrador", "orden", "uploaded_at")
    ordering = ("borrador", "orden")


# Register your models here.
