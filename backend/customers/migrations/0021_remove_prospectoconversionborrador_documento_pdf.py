"""Remove the single-document field of the conversion wizard's draft.

The draft kept the uploaded file in ``ProspectoConversionBorrador.documento_pdf``.
Each document is now a row of ``ProspectoConversionBorradorDocumento`` and
migration 0020 copied the existing file of every draft into it, so nothing
is lost by dropping the column.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0020_prospectoconversionborradordocumento"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="prospectoconversionborrador",
            name="documento_pdf",
        ),
    ]
