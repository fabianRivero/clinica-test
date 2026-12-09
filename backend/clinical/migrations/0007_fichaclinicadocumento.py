"""Give the medical record its own documents.

A ficha could carry a single scanned file (``FichaClinica.documento_escaneado``).
A clinic that scans a signed consent, an analysis and a treatment plan needs
more than one, so each document becomes a row of ``FichaClinicaDocumento``.

The legacy column stays for now: it is removed in a later migration, once the
endpoints and the signed-URL authorization read the new model. This migration
copies the existing files into the new table so no ficha loses its document.
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def copiar_documentos_existentes(apps, schema_editor):
    """Move the single document of every ficha into its own row."""
    FichaClinica = apps.get_model("clinical", "FichaClinica")
    FichaClinicaDocumento = apps.get_model("clinical", "FichaClinicaDocumento")
    for ficha in FichaClinica.objects.exclude(documento_escaneado="").exclude(
        documento_escaneado__isnull=True
    ):
        FichaClinicaDocumento.objects.create(
            ficha_id=ficha.pk,
            archivo=ficha.documento_escaneado,
            orden=0,
        )


def borrar_documentos_copiados(apps, schema_editor):
    """Reverse: nothing to undo (the legacy column is kept)."""


class Migration(migrations.Migration):

    dependencies = [
        ("clinical", "0006_fichacampo_opcion_defecto_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="FichaClinicaDocumento",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "archivo",
                    models.FileField(
                        blank=True,
                        null=True,
                        upload_to="fichas_clinicas/%Y/%m/",
                        validators=[
                            django.core.validators.FileExtensionValidator(
                                ["pdf", "jpg", "jpeg", "png", "webp"]
                            )
                        ],
                    ),
                ),
                ("orden", models.PositiveIntegerField(default=0)),
                ("uploaded_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "ficha",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="documentos",
                        to="clinical.fichaclinica",
                    ),
                ),
            ],
            options={
                "db_table": "ficha_clinica_documentos",
                "ordering": ("orden", "id"),
            },
        ),
        migrations.RunPython(copiar_documentos_existentes, borrar_documentos_copiados),
    ]
