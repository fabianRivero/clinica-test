from django.contrib import admin

from catalogs.models import (
    AntecedenteMedico,
    CirugiaEstetica,
    GradoDeshidratacion,
    GravedadAlergia,
    GrosorPiel,
    GrupoOpciones,
    ImplanteInjerto,
    Maquinaria,
    OpcionCatalogo,
    PatologiaCutanea,
    ProcEstetico,
    ProcEsteticosTipo,
    ProductoAlergia,
    Sector,
    ServicioConfig,
    TipoAlergia,
    TipoPiel,
    TipoServicio,
)


@admin.register(Sector)
class SectorAdmin(admin.ModelAdmin):
    list_display = ("nombre", "codigo", "activo", "orden")
    list_filter = ("activo",)
    search_fields = ("nombre", "codigo")
    ordering = ("orden", "nombre")


@admin.register(Maquinaria)
class MaquinariaAdmin(admin.ModelAdmin):
    """Back-office access to the rows the app catalog manages.

    The app catalog (`/cms/catalogos/maquinaria`) is the primary UI; this is
    the Django admin escape hatch for the same table.

    The `sucursal` FK renders as a select of branch NAMES (Sucursal.__str__
    is the branch name), the same contract the app catalog honours after
    `sucursalId` became a `select`. Leaving it empty means a global
    resource (visible in every branch).
    """

    list_display = ("nombre", "marca", "cantidad_total", "sucursal", "activo")
    list_filter = ("activo", "sucursal")
    search_fields = ("nombre", "marca")
    ordering = ("nombre",)


for model in (
    TipoServicio,
    ProcEsteticosTipo,
    ProcEstetico,
    ServicioConfig,
    AntecedenteMedico,
    ImplanteInjerto,
    CirugiaEstetica,
    GrupoOpciones,
    OpcionCatalogo,
    TipoPiel,
    GradoDeshidratacion,
    GrosorPiel,
    PatologiaCutanea,
    ProductoAlergia,
    TipoAlergia,
    GravedadAlergia,
):
    admin.site.register(model)

# Register your models here.
