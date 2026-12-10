from django.contrib import admin

from common.admin import BranchScopedAdmin
from clinical.models import (
    AnalisisEstetico,
    AnalisisEsteticoAlergia,
    FichaAntecedenteMedico,
    FichaCampo,
    FichaCirugiaEstetica,
    FichaClinica,
    FichaClinicaDocumento,
    FichaImplanteInjerto,
    FichaRespuestaCampo,
    FichaRespuestaOpcion,
    FichaSeccion,
    PatologiaPorAnalisis,
)


@admin.register(AnalisisEstetico)
class AnalisisEsteticoAdmin(admin.ModelAdmin):
    list_display = ("id", "paciente", "fecha_analisis", "tipo_piel", "grado_deshidratacion", "grosor_piel")
    list_filter = ("tipo_piel", "grado_deshidratacion", "grosor_piel")


@admin.register(FichaClinica)
class FichaClinicaAdmin(admin.ModelAdmin):
    list_display = ("id", "operacion", "fecha_ficha", "consentimiento_aceptado")
    list_filter = ("consentimiento_aceptado",)


@admin.register(FichaClinicaDocumento)
class FichaClinicaDocumentoAdmin(BranchScopedAdmin):
    """The documents attached to a clinical record.

    The file itself lives in the media storage (Spaces in production);
    this view is the metadata of the attachment.
    """

    branch_scope = ("ficha__operacion__paciente__sucursal_origen",)
    list_display = ("id", "ficha", "orden", "uploaded_at")
    search_fields = ("ficha__operacion__paciente__usuario__username",)
    ordering = ("ficha", "orden")


admin.site.register(PatologiaPorAnalisis)
admin.site.register(AnalisisEsteticoAlergia)

for model in (
    FichaAntecedenteMedico,
    FichaImplanteInjerto,
    FichaCirugiaEstetica,
    FichaSeccion,
    FichaCampo,
    FichaRespuestaCampo,
    FichaRespuestaOpcion,
):
    admin.site.register(model)
