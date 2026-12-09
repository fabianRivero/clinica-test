"""Tests for the ``purge_media`` management command.

The command deletes object-storage files that belong to database rows
older than a retention window. It is destructive, so every guard is
pinned here:

* dry-run by default — nothing is deleted without ``--execute``;
* the clinical tier (``fichas_clinicas/``, ``citas/``, ``operaciones/``)
  and the fiscal tier (``comprobantes_*``, ``facturas_gastos/``) need
  their own opt-in flag, and the clinical tier also needs the hold list;
* payments that are not ``APROBADO`` are held (a receipt under dispute
  is evidence, not garbage);
* an object whose key does not start with the target prefix is never
  deleted, and the hold list fails loud on an unknown label;
* one audit row is written per deleted object;
* the rows are released with an UPDATE, so the command never triggers
  the models' business side effects (a VIRTUAL payment must not blow
  up on its own validation when its receipt is purged).
"""

from __future__ import annotations

import os
import tempfile
from contextlib import redirect_stdout
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("DJANGO_USE_LOCAL_DB", "1")

import django  # noqa: E402

django.setup()

from django.core.files.base import ContentFile  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.core.management.base import CommandError  # noqa: E402
from django.test import TestCase, override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import Rol, Usuario  # noqa: E402
from audit.models import AuditLog  # noqa: E402
from billing.models import CuotaPlanPago, PagoRealizado  # noqa: E402
from catalogs.models import (  # noqa: E402
    ProcEstetico,
    ProcEsteticosTipo,
    ServicioConfig,
    Sucursal,
    TipoServicio,
)
from customers.models import Cliente  # noqa: E402
from clinical.models import FichaClinica, FichaClinicaDocumento  # noqa: E402
from operations.models import CitaMedica, Operacion, OperacionFoto  # noqa: E402


class _Graph:
    """Minimal model chain: branch -> client -> operation -> photos."""

    @staticmethod
    def build():
        branch = Sucursal.objects.create(nombre="Sucursal Centro", activa=True)
        rol = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        admin = Usuario.objects.create_user(
            username="admin.purge",
            password="password123",
            rol=rol,
            sucursal=branch,
        )
        tipo = TipoServicio.objects.create(tipo="Tratamiento")
        proc_tipo = ProcEsteticosTipo.objects.create(tipo="Facial")
        proc = ProcEstetico.objects.create(tipo_p_estetico=proc_tipo, proceso="Limpieza")
        service = ServicioConfig.objects.create(
            tipo_servicio=tipo,
            proc_estetico=proc,
            precio_base=Decimal("240.00"),
        )
        cliente_user = Usuario.objects.create_user(
            username="paciente.purge",
            password="password123",
        )
        cliente_user.sucursal = branch
        cliente_user.save()
        cliente = Cliente.objects.create(
            usuario=cliente_user,
            sucursal_origen=branch,
            fecha_nacimiento=timezone.localdate().replace(
                year=timezone.localdate().year - 25
            ),
            estado_cliente=Cliente.Estado.ACTIVO,
        )
        operacion = Operacion.objects.create(
            paciente=cliente,
            servicio_config=service,
            precio_total=Decimal("240.00"),
            cuotas_totales=2,
            sesiones_totales=1,
            estado=Operacion.Estado.EN_PROCESO,
        )
        return {
            "branch": branch,
            "admin": admin,
            "cliente": cliente,
            "operacion": operacion,
        }


class PurgeMediaTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="purge-media-test-"))
        self.graph = _Graph.build()
        self.storage_overrides = override_settings(
            MEDIA_ROOT=self.tmp,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}
            },
        )
        self.storage_overrides.enable()
        self.addCleanup(self.storage_overrides.disable)
        # An empty hold list: the clinical tier demands that the operator
        # points at the list of expedientes under special retention.
        self.hold = self.tmp / "hold.txt"
        self.hold.write_text("", encoding="utf-8")

    # ---- helpers ---------------------------------------------------------

    def _clinico(self, *args, **kwargs):
        """Call the command with the clinical tier unlocked.

        These tests have no expedientes under special retention, so the
        operator declares it explicitly.
        """
        return call_command(
            "purge_media",
            "--prefix=operaciones/",
            "--allow-clinical",
            "--sin-retencion-especial",
            *args,
            **kwargs,
        )

    def _fiscal(self, *args, **kwargs):
        """Call the command with the fiscal tier unlocked."""
        return call_command(
            "purge_media",
            "--prefix=comprobantes_pagos/",
            "--allow-fiscal",
            *args,
            **kwargs,
        )

    def _foto(self, *, operacion=None, dias=0, kind="antes"):
        """Create an ``OperacionFoto`` whose file is ``dias`` days old."""
        operacion = operacion or self.graph["operacion"]
        foto = OperacionFoto.objects.create(
            operacion=operacion,
            kind=kind,
            imagen=SimpleUploadedFile(
                f"{kind}.png", b"contenido-foto", content_type="image/png"
            ),
        )
        OperacionFoto.objects.filter(pk=foto.pk).update(
            uploaded_at=timezone.now() - timedelta(days=dias)
        )
        foto.refresh_from_db()
        return foto

    def _pago(self, *, estado=PagoRealizado.EstadoVerificacion.APROBADO, metodo="FISICO", nombre="comprobante.pdf"):
        cuota = CuotaPlanPago.objects.create(
            operacion=self.graph["operacion"],
            nro_cuota=1,
            fecha_vencimiento=timezone.localdate(),
            monto_programado=Decimal("120.00"),
        )
        # ``PagoRealizado.clean()`` demands a verifier for every settled or
        # rejected row (only a still-pending payment has none).
        revisado = estado != PagoRealizado.EstadoVerificacion.PENDIENTE
        # A VIRTUAL payment has no physical amount: the model validates the
        # breakdown on every save.
        virtual = metodo == PagoRealizado.MetodoPago.VIRTUAL
        pago = PagoRealizado.objects.create(
            cuota=cuota,
            monto_pagado=Decimal("120.00"),
            metodo_pago=metodo,
            monto_fisico=Decimal("0") if virtual else Decimal("120.00"),
            monto_virtual=Decimal("120.00") if virtual else Decimal("0"),
            estado_verificacion=estado,
            verificado_por=self.graph["admin"] if revisado else None,
            fecha_verificacion=timezone.now() if revisado else None,
            # The receipt has to be attached at creation: a VIRTUAL payment
            # demands one on every save.
            comprobante_url=SimpleUploadedFile(nombre, b"%PDF"),
        )
        # The row must be older than the retention window to be a candidate.
        PagoRealizado.objects.filter(pk=pago.pk).update(
            created_at=timezone.now() - timedelta(days=400)
        )
        pago.refresh_from_db()
        return pago

    # ---- guards ----------------------------------------------------------

    def test_dry_run_deletes_nothing(self):
        foto = self._foto(dias=400)
        ruta = self.tmp / foto.imagen.name

        self._clinico("--older-than-days=180")

        self.assertTrue(ruta.exists(), "dry-run must not delete the file")
        self.assertTrue(OperacionFoto.objects.filter(pk=foto.pk).exists())
        self.assertEqual(AuditLog.objects.count(), 0)

    def test_execute_deletes_the_object_and_the_row(self):
        foto = self._foto(dias=400)
        ruta = self.tmp / foto.imagen.name
        nombre = foto.imagen.name

        self._clinico("--older-than-days=180", "--execute")

        self.assertFalse(ruta.exists(), "the object must be deleted")
        self.assertFalse(
            OperacionFoto.objects.filter(pk=foto.pk).exists(),
            "the row that referenced the object must be deleted too",
        )
        audit = AuditLog.objects.filter(action="MEDIA_PURGED").first()
        self.assertIsNotNone(audit, "a purge must be auditable")
        self.assertEqual(audit.resource_path, nombre)

    def test_only_rows_older_than_the_window_are_purged(self):
        vieja = self._foto(dias=400, kind="antes")
        reciente = self._foto(dias=10, kind="despues")
        ruta_vieja = self.tmp / vieja.imagen.name
        ruta_reciente = self.tmp / reciente.imagen.name

        self._clinico("--older-than-days=180", "--execute")

        self.assertFalse(ruta_vieja.exists())
        self.assertTrue(ruta_reciente.exists(), "recent files must survive")
        self.assertTrue(OperacionFoto.objects.filter(pk=reciente.pk).exists())

    def test_clinical_tier_requires_the_explicit_flag(self):
        cita = CitaMedica.objects.create(
            operacion=self.graph["operacion"],
            sucursal=self.graph["branch"],
            fecha_hora=timezone.now() - timedelta(days=400),
        )

        with self.assertRaises(CommandError) as ctx:
            call_command("purge_media", "--prefix=citas/", "--older-than-days=180", "--execute")

        self.assertIn("--allow-clinical", str(ctx.exception))
        self.assertTrue(CitaMedica.objects.filter(pk=cita.pk).exists())

    def test_clinical_tier_requires_the_hold_list(self):
        """Without the hold list the operator cannot assert that the
        expedientes in "seccion especial" are listed."""
        with self.assertRaises(CommandError) as ctx:
            call_command(
                "purge_media",
                "--prefix=operaciones/",
                "--allow-clinical",
                "--older-than-days=180",
                "--execute",
            )

        self.assertIn("--skip-ids", str(ctx.exception))

    def test_empty_hold_list_does_not_satisfy_the_requirement(self):
        """A hold list full of comments is not a hold list: the operator
        has to declare that there are no expedientes under retention."""
        lista = self.tmp / "hold_vacio.txt"
        lista.write_text("# ningun expediente en retencion especial\n", encoding="utf-8")

        with self.assertRaises(CommandError) as ctx:
            call_command(
                "purge_media",
                "--prefix=operaciones/",
                "--allow-clinical",
                "--older-than-days=180",
                "--skip-ids=%s" % lista,
                "--execute",
            )

        self.assertIn("--sin-retencion-especial", str(ctx.exception))

    def test_missing_hold_list_file_fails_cleanly(self):
        """A typo in the hold list path must not raise a stack trace."""
        with self.assertRaises(CommandError) as ctx:
            call_command(
                "purge_media",
                "--prefix=operaciones/",
                "--allow-clinical",
                "--older-than-days=180",
                "--skip-ids=%s" % (self.tmp / "no-existe.txt"),
                "--execute",
            )

        self.assertIn("--skip-ids", str(ctx.exception))

    def test_fiscal_tier_requires_the_explicit_flag(self):
        with self.assertRaises(CommandError) as ctx:
            call_command(
                "purge_media",
                "--prefix=facturas_gastos/",
                "--older-than-days=180",
                "--execute",
            )

        self.assertIn("--allow-fiscal", str(ctx.exception))

    def test_default_run_never_touches_the_clinical_tier(self):
        """The default run only covers the policy tier: a clinical photo
        survives even when it is ancient."""
        foto = self._foto(dias=4000)
        ruta = self.tmp / foto.imagen.name

        call_command("purge_media", "--older-than-days=180", "--execute")

        self.assertTrue(
            ruta.exists(), "the default run must not delete clinical media"
        )
        self.assertTrue(OperacionFoto.objects.filter(pk=foto.pk).exists())

    def test_default_run_never_touches_the_fiscal_tier(self):
        pago = self._pago()
        ruta = self.tmp / pago.comprobante_url.name

        call_command("purge_media", "--older-than-days=180", "--execute")

        self.assertTrue(
            ruta.exists(), "the default run must not delete fiscal evidence"
        )
        self.assertTrue(PagoRealizado.objects.filter(pk=pago.pk).exists())

    def test_skip_ids_are_preserved(self):
        foto = self._foto(dias=400)
        lista = self.tmp / "skip.txt"
        lista.write_text(f"operations.OperacionFoto:{foto.pk}\n", encoding="utf-8")

        call_command(
            "purge_media",
            "--prefix=operaciones/",
            "--allow-clinical",
            "--older-than-days=180",
            "--skip-ids=%s" % lista,
            "--execute",
        )
        self.assertTrue(
            OperacionFoto.objects.filter(pk=foto.pk).exists(),
            "a row in the skip list must survive",
        )
        self.assertTrue((self.tmp / foto.imagen.name).exists())

    def test_skip_ids_accept_the_lowercase_model_label(self):
        """Django's own convention is ``app_label.modelname``."""
        foto = self._foto(dias=400)
        lista = self.tmp / "skip.txt"
        lista.write_text(f"operations.operacionfoto:{foto.pk}\n", encoding="utf-8")

        call_command(
            "purge_media",
            "--prefix=operaciones/",
            "--allow-clinical",
            "--older-than-days=180",
            "--skip-ids=%s" % lista,
            "--execute",
        )

        self.assertTrue(
            OperacionFoto.objects.filter(pk=foto.pk).exists(),
            "the lowercase label must be honoured too",
        )

    def test_unknown_skip_label_aborts_the_run(self):
        """A typo in the hold list must fail loud, not fail open."""
        foto = self._foto(dias=400)
        lista = self.tmp / "skip.txt"
        lista.write_text("operations.NoExiste:%d\n" % foto.pk, encoding="utf-8")

        with self.assertRaises(CommandError):
            call_command(
                "purge_media",
                "--prefix=operaciones/",
                "--allow-clinical",
                "--older-than-days=180",
                "--skip-ids=%s" % lista,
                "--execute",
            )

        self.assertTrue(
            OperacionFoto.objects.filter(pk=foto.pk).exists(),
            "nothing may be deleted when the hold list is broken",
        )

    def test_object_outside_the_target_prefix_is_not_deleted(self):
        """A legacy row can point anywhere in the bucket: the row name is
        forced outside the prefix (the upload_to always prefixes it)."""
        pago = self._pago()
        PagoRealizado.objects.filter(pk=pago.pk).update(
            comprobante_url="seed_pago.pdf"
        )
        pago.refresh_from_db()
        nombre = pago.comprobante_url.name
        self.assertFalse(nombre.startswith("comprobantes_pagos/"))
        ruta = self.tmp / "comprobantes_pagos" / "2026" / "12" / "comprobante.pdf"

        self._fiscal("--older-than-days=180", "--execute")

        self.assertTrue(
            ruta.exists(),
            "an object outside the target prefix must not be deleted",
        )
        self.assertTrue(PagoRealizado.objects.filter(pk=pago.pk).exists())

    def test_future_appointment_photos_are_not_purged(self):
        """The photos belong to the appointment date, not to the date the
        cita was scheduled."""
        cita = CitaMedica.objects.create(
            operacion=self.graph["operacion"],
            sucursal=self.graph["branch"],
            fecha_hora=timezone.now() + timedelta(days=2),
            foto_antes=SimpleUploadedFile("antes.png", b"x", content_type="image/png"),
        )
        CitaMedica.objects.filter(pk=cita.pk).update(
            created_at=timezone.now() - timedelta(days=400)
        )
        cita.refresh_from_db()
        ruta = self.tmp / cita.foto_antes.name

        call_command(
            "purge_media",
            "--prefix=citas/",
            "--allow-clinical",
            "--sin-retencion-especial",
            "--older-than-days=180",
            "--execute",
        )

        self.assertTrue(
            ruta.exists(), "photos of an upcoming appointment must survive"
        )

    # ---- payments --------------------------------------------------------

    def test_payment_in_a_non_approved_state_is_held(self):
        pago = self._pago(estado=PagoRealizado.EstadoVerificacion.PENDIENTE)

        self._fiscal("--older-than-days=180", "--execute")

        self.assertTrue(
            PagoRealizado.objects.filter(pk=pago.pk).exists(),
            "an unapproved payment is held",
        )

    def test_rejected_payment_keeps_its_receipt(self):
        pago = self._pago(estado=PagoRealizado.EstadoVerificacion.RECHAZADO)

        self._fiscal("--older-than-days=180", "--execute")

        self.assertTrue(
            PagoRealizado.objects.filter(pk=pago.pk).exists(),
            "a rejected payment is evidence, not garbage",
        )

    def test_approved_payment_is_purged(self):
        pago = self._pago(estado=PagoRealizado.EstadoVerificacion.APROBADO)
        ruta = self.tmp / pago.comprobante_url.name

        self._fiscal("--older-than-days=180", "--execute")

        self.assertFalse(ruta.exists())
        pago.refresh_from_db()
        self.assertFalse(pago.comprobante_url, "the field must be cleared")

    def test_virtual_payment_is_purged_without_crashing(self):
        """A VIRTUAL payment (the default method) demands its receipt on
        every save: the purge must not go through ``save()``."""
        pago = self._pago(metodo=PagoRealizado.MetodoPago.VIRTUAL)
        ruta = self.tmp / pago.comprobante_url.name

        self._fiscal("--older-than-days=180", "--execute")

        self.assertFalse(ruta.exists())
        self.assertTrue(PagoRealizado.objects.filter(pk=pago.pk).exists())
        pago.refresh_from_db()
        self.assertFalse(pago.comprobante_url)

    # ---- limit -----------------------------------------------------------

    def test_missing_object_is_reported_as_absent(self):
        """A row pointing at an object that is already gone is reported
        apart: it is not a 0-byte file."""
        foto = self._foto(dias=400)
        ruta = self.tmp / foto.imagen.name
        ruta.unlink()

        salida = StringIO()
        with redirect_stdout(salida):
            self._clinico("--older-than-days=180")

        self.assertIn("ya no existen en el almacenamiento", salida.getvalue())

    def test_s3_style_404_is_reported_as_absent(self):
        """Against S3 a missing object raises botocore's ClientError, not
        FileNotFoundError: that branch is the one that runs in production."""
        foto = self._foto(dias=400)

        class _ClientError(Exception):
            def __init__(self, status):
                super().__init__("Not Found")
                self.response = {"ResponseMetadata": {"HTTPStatusCode": status}}

        with mock.patch(
            "django.core.files.storage.default_storage.size",
            side_effect=_ClientError(404),
        ):
            salida = StringIO()
            with redirect_stdout(salida):
                self._clinico("--older-than-days=180")

        self.assertIn("ya no existen en el almacenamiento", salida.getvalue())

    def test_audit_annotation_fits_the_column(self):
        """`denial_reason` is varchar(64): SQLite does not enforce it but
        Postgres does, so the truncation has to be asserted here."""
        foto = self._foto(dias=400)

        class _Boom(Exception):
            pass

        with mock.patch(
            "django.core.files.storage.default_storage.delete",
            side_effect=_Boom("x" * 200),
        ):
            with redirect_stdout(StringIO()):
                self._clinico("--older-than-days=180", "--execute")

        audit = AuditLog.objects.filter(action="MEDIA_PURGED").first()
        self.assertIsNotNone(audit)
        self.assertTrue(audit.denial_reason.startswith("delete_failed:"))
        self.assertLessEqual(len(audit.denial_reason), 64)
        # The row and the object survive a failed deletion.
        self.assertTrue(OperacionFoto.objects.filter(pk=foto.pk).exists())
        self.assertTrue((self.tmp / foto.imagen.name).exists())

    def test_dry_run_projects_the_limit(self):
        """The dry-run has to project the same budget the execution uses."""
        for kind in ("antes", "despues"):
            self._foto(dias=400, kind=kind)

        salida = StringIO()
        with redirect_stdout(salida):
            self._clinico("--older-than-days=180", "--limit=1")

        texto = salida.getvalue()
        self.assertIn("1 de los 2 candidatos", texto)
        self.assertIn("1 quedan para la proxima corrida", texto)

    def test_limit_caps_the_number_of_deletions(self):
        primera = self._foto(dias=400, kind="antes")
        segunda = self._foto(dias=400, kind="despues")

        self._clinico("--older-than-days=180", "--limit=1", "--execute")

        self.assertEqual(OperacionFoto.objects.count(), 1)
        self.assertNotEqual(
            OperacionFoto.objects.filter(pk=primera.pk).exists(),
            OperacionFoto.objects.filter(pk=segunda.pk).exists(),
            "exactly one of the two must have been purged",
        )


class PurgeMedicalRecordsTests(TestCase):
    """The documents of a medical record are dated by the record.

    A document uploaded today into a ten-year-old expediente still belongs
    to that expediente: the retention window follows the record, not the
    upload.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="purge-fichas-test-"))
        self.graph = _Graph.build()
        self.storage_overrides = override_settings(
            MEDIA_ROOT=self.tmp,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}
            },
        )
        self.storage_overrides.enable()
        self.addCleanup(self.storage_overrides.disable)

    def _ficha_con_documentos(self, *, dias_ficha=0, cantidad=1):
        ficha = FichaClinica.objects.create(
            operacion=self.graph["operacion"],
            fecha_ficha=timezone.localdate() - timedelta(days=dias_ficha),
        )
        documentos = []
        for indice in range(cantidad):
            documento = FichaClinicaDocumento.objects.create(
                ficha=ficha,
                archivo=SimpleUploadedFile(
                    f"documento{indice}.pdf", b"%PDF-1.4", content_type="application/pdf"
                ),
                orden=indice,
            )
            documentos.append(documento)
        return ficha, documentos

    def _purgar(self, *args, **kwargs):
        return call_command(
            "purge_media",
            "--prefix=fichas_clinicas/",
            "--allow-clinical",
            "--sin-retencion-especial",
            *args,
            **kwargs,
        )

    def test_the_document_of_an_old_record_is_purged(self):
        ficha, documentos = self._ficha_con_documentos(dias_ficha=400)

        self._purgar("--older-than-days=180", "--execute")

        self.assertFalse(FichaClinicaDocumento.objects.filter(pk=documentos[0].pk).exists())
        self.assertFalse((self.tmp / documentos[0].archivo.name).exists())
        # The record itself survives: only its file was purged.
        self.assertTrue(FichaClinica.objects.filter(pk=ficha.pk).exists())

    def test_the_document_of_a_recent_record_is_kept(self):
        _ficha, documentos = self._ficha_con_documentos(dias_ficha=10)

        self._purgar("--older-than-days=180", "--execute")

        self.assertTrue(FichaClinicaDocumento.objects.filter(pk=documentos[0].pk).exists())

    def test_a_retained_record_keeps_every_document(self):
        """The hold list names the record, not the document."""
        ficha, documentos = self._ficha_con_documentos(dias_ficha=400, cantidad=3)
        lista = self.tmp / "retencion.txt"
        lista.write_text(f"clinical.FichaClinica:{ficha.pk}\n", encoding="utf-8")

        self._purgar(
            "--older-than-days=180",
            "--skip-ids=%s" % lista,
            "--execute",
        )

        for documento in documentos:
            self.assertTrue(
                FichaClinicaDocumento.objects.filter(pk=documento.pk).exists(),
                "a retained record keeps all of its documents",
            )
