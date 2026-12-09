from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from common.models import TimeStampedModel


class AnalisisEstetico(TimeStampedModel):
    paciente = models.ForeignKey(
        "customers.Cliente",
        on_delete=models.CASCADE,
        related_name="analisis_esteticos",
    )
    fecha_analisis = models.DateField(default=timezone.localdate)
    tipo_piel = models.ForeignKey(
        "catalogs.TipoPiel",
        on_delete=models.PROTECT,
        related_name="analisis_esteticos",
    )
    grado_deshidratacion = models.ForeignKey(
        "catalogs.GradoDeshidratacion",
        on_delete=models.PROTECT,
        related_name="analisis_esteticos",
    )
    grosor_piel = models.ForeignKey(
        "catalogs.GrosorPiel",
        on_delete=models.PROTECT,
        related_name="analisis_esteticos",
    )
    observaciones = models.TextField(blank=True)
    # Lista libre de productos a los que el cliente es alergico, capturada
    # durante el analisis estetico de la ficha medica. Cada item es texto
    # libre (max 120 chars por entrada) para no obligar al admin a
    # seleccionar de un catalogo que suele estar vacio. Se persiste como
    # JSON para que la lista sobreviva a reordenamientos sin tener que
    # agregar una tabla paralela solo para este caso. Queda en blanco si
    # el cliente no reporta alergias.
    alergias_productos_texto = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "analisis_estetico"
        ordering = ("-fecha_analisis",)

    def __str__(self):
        return f"Analisis #{self.pk} - {self.paciente}"


class PatologiaPorAnalisis(TimeStampedModel):
    analisis = models.ForeignKey(
        "clinical.AnalisisEstetico",
        on_delete=models.CASCADE,
        related_name="patologias_rel",
    )
    patologia = models.ForeignKey(
        "catalogs.PatologiaCutanea",
        on_delete=models.PROTECT,
        related_name="analisis_rel",
    )

    class Meta:
        db_table = "patologias_por_analisis"
        constraints = [
            models.UniqueConstraint(
                fields=("analisis", "patologia"),
                name="uniq_patologia_por_analisis",
            )
        ]

    def __str__(self):
        return f"{self.analisis} - {self.patologia}"


class AnalisisEsteticoAlergia(TimeStampedModel):
    analisis = models.ForeignKey(
        "clinical.AnalisisEstetico",
        on_delete=models.CASCADE,
        related_name="alergias",
    )
    producto_alergia = models.ForeignKey(
        "catalogs.ProductoAlergia",
        on_delete=models.PROTECT,
        related_name="analisis_rel",
    )
    tipo_alergia = models.ForeignKey(
        "catalogs.TipoAlergia",
        on_delete=models.PROTECT,
        related_name="analisis_rel",
    )
    gravedad = models.ForeignKey(
        "catalogs.GravedadAlergia",
        on_delete=models.PROTECT,
        related_name="analisis_rel",
    )
    detalle_reaccion = models.TextField(blank=True)

    class Meta:
        db_table = "analisis_estetico_alergias"
        constraints = [
            models.UniqueConstraint(
                fields=("analisis", "producto_alergia", "tipo_alergia", "gravedad"),
                name="uniq_analisis_producto_tipo_gravedad",
            )
        ]

    def __str__(self):
        return f"{self.analisis} - {self.producto_alergia}"


class FichaClinica(TimeStampedModel):
    operacion = models.OneToOneField(
        "operations.Operacion",
        on_delete=models.CASCADE,
        related_name="ficha_clinica",
    )
    fecha_ficha = models.DateField(default=timezone.localdate)
    motivo_consulta = models.TextField(blank=True)
    observaciones = models.TextField(blank=True)
    firma_paciente_ci = models.CharField(max_length=120, blank=True)
    firma_paciente_url = models.CharField(max_length=255, blank=True)
    # The scanned ficha can be uploaded as a PDF or as an image
    # (jpg/jpeg/png/webp). The validator accepts either; the wizard UI
    # is responsible for telling the operator which format the
    # scanned file is in. Field was renamed from
    # ``documento_escaneado_pdf`` to ``documento_escaneado`` in
    # migration 0005 of clinical so the storage layer no longer
    # assumes PDF.
    documento_escaneado = models.FileField(
        upload_to="fichas_clinicas/%Y/%m/",
        blank=True,
        null=True,
        validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp"])],
    )
    consentimiento_aceptado = models.BooleanField(default=False)

    class Meta:
        db_table = "ficha_clinica"
        ordering = ("-fecha_ficha",)

    def __str__(self):
        return f"Ficha clinica - Operacion #{self.operacion_id}"


class FichaAntecedenteMedico(TimeStampedModel):
    class TipoAntecedente(models.TextChoices):
        FAMILIAR = "FAMILIAR", "Familiar"
        PERSONAL = "PERSONAL", "Personal"

    ficha = models.ForeignKey(
        "clinical.FichaClinica",
        on_delete=models.CASCADE,
        related_name="antecedentes",
    )
    antecedente = models.ForeignKey(
        "catalogs.AntecedenteMedico",
        on_delete=models.PROTECT,
        related_name="fichas_rel",
    )
    tipo_antecedente = models.CharField(max_length=10, choices=TipoAntecedente.choices)
    detalle = models.TextField(blank=True)

    class Meta:
        db_table = "ficha_antecedentes_medicos"
        constraints = [
            models.UniqueConstraint(
                fields=("ficha", "antecedente", "tipo_antecedente"),
                name="uniq_ficha_antecedente_tipo",
            )
        ]

    def __str__(self):
        return f"{self.tipo_antecedente} - {self.antecedente}"


class FichaImplanteInjerto(TimeStampedModel):
    ficha = models.ForeignKey(
        "clinical.FichaClinica",
        on_delete=models.CASCADE,
        related_name="implantes",
    )
    implante = models.ForeignKey(
        "catalogs.ImplanteInjerto",
        on_delete=models.PROTECT,
        related_name="fichas_rel",
    )
    detalle = models.TextField(blank=True)

    class Meta:
        db_table = "ficha_implantes_injertos"
        constraints = [
            models.UniqueConstraint(
                fields=("ficha", "implante"),
                name="uniq_ficha_implante",
            )
        ]

    def __str__(self):
        return f"{self.implante} - Ficha #{self.ficha_id}"


class FichaCirugiaEstetica(TimeStampedModel):
    ficha = models.ForeignKey(
        "clinical.FichaClinica",
        on_delete=models.CASCADE,
        related_name="cirugias",
    )
    cirugia = models.ForeignKey(
        "catalogs.CirugiaEstetica",
        on_delete=models.PROTECT,
        related_name="fichas_rel",
    )
    hace_cuanto_tiempo = models.CharField(max_length=120, blank=True)
    detalle = models.TextField(blank=True)

    class Meta:
        db_table = "ficha_cirugias_esteticas"
        constraints = [
            models.UniqueConstraint(
                fields=("ficha", "cirugia"),
                name="uniq_ficha_cirugia",
            )
        ]

    def __str__(self):
        return f"{self.cirugia} - Ficha #{self.ficha_id}"


class FichaSeccion(TimeStampedModel):
    proc_estetico = models.ForeignKey(
        "catalogs.ProcEstetico",
        on_delete=models.CASCADE,
        related_name="secciones_ficha",
        null=True,
        blank=True,
    )
    sector = models.ForeignKey(
        "catalogs.Sector",
        on_delete=models.SET_NULL,
        related_name="ficha_secciones",
        null=True,
        blank=True,
    )
    codigo = models.CharField(max_length=80)
    nombre = models.CharField(max_length=120)
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        db_table = "ficha_secciones"
        ordering = ("proc_estetico", "orden", "nombre")
        constraints = [
            models.UniqueConstraint(
                fields=("proc_estetico", "codigo"),
                name="uniq_proc_codigo_seccion",
            )
        ]

    def __str__(self):
        scope = self.proc_estetico or self.sector
        return f"{scope} - {self.nombre}"


class FichaCampo(TimeStampedModel):
    class TipoCampo(models.TextChoices):
        TEXTO = "TEXTO", "Texto"
        NUMERO = "NUMERO", "Numero"
        FECHA = "FECHA", "Fecha"
        BOOLEANO = "BOOLEANO", "Booleano"
        SELECCION = "SELECCION", "Seleccion unica"
        MULTISELECCION = "MULTISELECCION", "Seleccion multiple"

    seccion = models.ForeignKey(
        "clinical.FichaSeccion",
        on_delete=models.CASCADE,
        related_name="campos",
    )
    codigo = models.CharField(max_length=80)
    etiqueta = models.CharField(max_length=150)
    tipo_campo = models.CharField(max_length=20, choices=TipoCampo.choices)
    grupo_opciones = models.ForeignKey(
        "catalogs.GrupoOpciones",
        on_delete=models.PROTECT,
        related_name="campos",
        null=True,
        blank=True,
    )
    es_multiple = models.BooleanField(default=False)
    permite_detalle = models.BooleanField(default=False)
    requerido = models.BooleanField(default=False)
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)

    # Valor por defecto del campo. Cuando la persona lo deja en blanco, el
    # backend graba este valor en vez de bloquear el paso: asi la ficha se
    # completa sola sin que el registro afirme un dato que nadie verifico.
    # Para un campo de seleccion es la opcion del grupo; para un campo de
    # texto es el literal (por ejemplo "Sin especificar").
    opcion_defecto = models.ForeignKey(
        "catalogs.OpcionCatalogo",
        on_delete=models.SET_NULL,
        related_name="campos_con_defecto",
        null=True,
        blank=True,
    )
    valor_defecto_texto = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "ficha_campos"
        ordering = ("seccion", "orden", "etiqueta")
        constraints = [
            models.UniqueConstraint(
                fields=("seccion", "codigo"),
                name="uniq_seccion_codigo_campo",
            )
        ]

    def __str__(self):
        return self.etiqueta


class FichaClinicaDocumento(TimeStampedModel):
    """A document (PDF or image) attached to a medical record.

    The scanned ficha used to live in a single ``FileField`` on
    ``FichaClinica``, so a record could carry only one attachment. A clinic
    that scans a signed consent, an analysis and a treatment plan needs
    more than one, so each document is a row of its own, ordered.
    """

    ficha = models.ForeignKey(
        "clinical.FichaClinica",
        on_delete=models.CASCADE,
        related_name="documentos",
    )
    archivo = models.FileField(
        upload_to="fichas_clinicas/%Y/%m/",
        blank=True,
        null=True,
        validators=[FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp"])],
    )
    orden = models.PositiveIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "ficha_clinica_documentos"
        ordering = ("orden", "id")

    def __str__(self):
        return self.archivo.name or f"Documento {self.pk}"


class FichaRespuestaCampo(TimeStampedModel):
    ficha = models.ForeignKey(
        "clinical.FichaClinica",
        on_delete=models.CASCADE,
        related_name="respuestas_campos",
    )
    campo = models.ForeignKey(
        "clinical.FichaCampo",
        on_delete=models.PROTECT,
        related_name="respuestas",
    )
    valor_texto = models.TextField(blank=True)
    valor_numero = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    valor_fecha = models.DateField(null=True, blank=True)
    valor_booleano = models.BooleanField(null=True, blank=True)
    detalle = models.TextField(blank=True)

    class Meta:
        db_table = "ficha_respuestas_campos"
        constraints = [
            models.UniqueConstraint(
                fields=("ficha", "campo"),
                name="uniq_ficha_campo_respuesta",
            )
        ]

    def __str__(self):
        return f"Ficha #{self.ficha_id} - {self.campo}"


class FichaRespuestaOpcion(TimeStampedModel):
    respuesta = models.ForeignKey(
        "clinical.FichaRespuestaCampo",
        on_delete=models.CASCADE,
        related_name="opciones_seleccionadas",
    )
    opcion = models.ForeignKey(
        "catalogs.OpcionCatalogo",
        on_delete=models.PROTECT,
        related_name="respuestas",
    )

    class Meta:
        db_table = "ficha_respuestas_opciones"
        constraints = [
            models.UniqueConstraint(
                fields=("respuesta", "opcion"),
                name="uniq_respuesta_opcion",
            )
        ]

    def __str__(self):
        return f"{self.respuesta} - {self.opcion}"
