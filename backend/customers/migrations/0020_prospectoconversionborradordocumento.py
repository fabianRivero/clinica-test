"""Keep the documents uploaded in the conversion wizard.

The wizard stored the scanned file in a single ``FileField`` on the draft
(``ProspectoConversionBorrador.documento_pdf``) so a tab left open overnight
kept one attachment at most. Each document is now a row of
``ProspectoConversionBorradorDocumento``.

This migration copies the existing file of every draft into the new table, so
no draft loses its document.
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def copiar_documentos_existentes(apps, schema_editor):
    """Move the single document of every draft into its own row."""
    Borrador = apps.get_model("customers", "ProspectoConversionBorrador")
    Documento = apps.get_model("customers", "ProspectoConversionBorradorDocumento")
    for borrador in Borrador.objects.exclude(documento_pdf="").exclude(
        documento_pdf__isnull=True
    ):
        Documento.objects.create(
            borrador_id=borrador.pk,
            archivo=borrador.documento_pdf,
            orden=0,
        )


def borrar_documentos_copiados(apps, schema_editor):
    """Reverse: nothing to undo (the legacy column is kept)."""


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0019_alter_cliente_external_id"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProspectoConversionBorradorDocumento",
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
                        upload_to="conversiones/borradores/",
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
                    "borrador",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="documentos",
                        to="customers.prospectoconversionborrador",
                    ),
                ),
            ],
            options={
                "db_table": "prospectos_conversion_borrador_documentos",
                "ordering": ("orden", "id"),
            },
        ),
        migrations.RunPython(copiar_documentos_existentes, borrar_documentos_copiados),
    ]
