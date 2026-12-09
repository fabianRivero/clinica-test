"""Remove the single-document field of the medical record.

The scanned ficha used to live in ``FichaClinica.documento_escaneado``, so
a record could carry only one attachment. Each document is now a row of
``FichaClinicaDocumento`` and migration 0007 copied the existing file of
every record into it, so nothing is lost by dropping the column.

The column is dropped for good: the endpoints, the signed-URL
authorization and the media purge all read the new model.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("clinical", "0007_fichaclinicadocumento"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="fichaclinica",
            name="documento_escaneado",
        ),
    ]
