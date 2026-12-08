"""Add the per-field default value to the medical-record template.

The medical step used to demand a value for EVERY field of the template, no
matter what the ``requerido`` flag said: a professional had to answer 13
questions for a depilation and 9 for a tattoo removal before the wizard let
them move on.

These two columns carry the value to write when the field is left blank:

* ``opcion_defecto`` — the option of the field's group (for a select);
* ``valor_defecto_texto`` — the literal (for a text field, e.g.
  "Sin especificar").

Both are optional: a field without a default simply keeps its current
behaviour. The next migration wires them into the validation so a blank
field is completed instead of blocking the step.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalogs', '0011_sucursal_dp4500_service_key_id'),
        ('clinical', '0005_rename_fichaclinica_documento_escaneado'),
    ]

    operations = [
        migrations.AddField(
            model_name='fichacampo',
            name='opcion_defecto',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='campos_con_defecto', to='catalogs.opcioncatalogo'),
        ),
        migrations.AddField(
            model_name='fichacampo',
            name='valor_defecto_texto',
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
