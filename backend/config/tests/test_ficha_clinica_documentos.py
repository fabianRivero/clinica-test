"""Tests for the medical record documents.

The scanned ficha used to live in a single ``FileField``; each document is
now a row of ``FichaClinicaDocumento``, ordered.
"""

from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import Rol, Usuario
from catalogs.models import (
    ProcEstetico,
    ProcEsteticosTipo,
    ServicioConfig,
    TipoServicio,
)
from clinical.models import FichaClinica, FichaClinicaDocumento
from customers.models import Cliente
from operations.models import Operacion


class FichaClinicaDocumentoTests(TestCase):
    def setUp(self):
        rol = Rol.objects.create(rol="CLIENTE")
        usuario = Usuario.objects.create_user(
            username="cli.documentos",
            password="x",
            primer_nombre="Cli",
            rol=rol,
        )
        self.cliente = Cliente.objects.create(
            usuario=usuario, fecha_nacimiento=date(1990, 1, 1)
        )
        tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser")
        proc = ProcEstetico.objects.create(tipo_p_estetico=tipo_proc, proceso="Depilacion")
        servicio = ServicioConfig.objects.create(
            tipo_servicio=TipoServicio.objects.create(tipo="Tratamiento estetico"),
            proc_estetico=proc,
            precio_base=Decimal("100.00"),
        )
        self.operacion = Operacion.objects.create(
            paciente=self.cliente,
            servicio_config=servicio,
            precio_total=Decimal("100.00"),
        )

    def _ficha(self):
        return FichaClinica.objects.create(operacion=self.operacion)

    def test_a_ficha_can_carry_several_documents(self):
        ficha = self._ficha()

        primero = FichaClinicaDocumento.objects.create(
            ficha=ficha,
            archivo=SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4"),
            orden=1,
        )
        segundo = FichaClinicaDocumento.objects.create(
            ficha=ficha,
            archivo=SimpleUploadedFile("analisis.jpg", b"\xff\xd8\xff"),
            orden=2,
        )

        self.assertEqual(ficha.documentos.count(), 2)
        self.assertEqual(
            list(ficha.documentos.order_by("orden").values_list("id", flat=True)),
            [primero.pk, segundo.pk],
        )

    def test_the_documents_of_a_ficha_are_ordered(self):
        ficha = self._ficha()
        FichaClinicaDocumento.objects.create(
            ficha=ficha, archivo=SimpleUploadedFile("b.pdf", b"b"), orden=5
        )
        FichaClinicaDocumento.objects.create(
            ficha=ficha, archivo=SimpleUploadedFile("a.pdf", b"a"), orden=1
        )

        # El storage renombra el archivo para evitar colisiones: se compara
        # el nombre guardado, no el que se subio.
        self.assertEqual(
            [d.archivo.name.rsplit("/", 1)[-1] for d in ficha.documentos.all()][0].startswith("a"),
            True,
        )
        self.assertEqual(
            [d.archivo.name.rsplit("/", 1)[-1] for d in ficha.documentos.all()][1].startswith("b"),
            True,
        )

    def test_deleting_the_ficha_deletes_its_documents(self):
        ficha = self._ficha()
        FichaClinicaDocumento.objects.create(
            ficha=ficha, archivo=SimpleUploadedFile("a.pdf", b"a")
        )
        self.assertEqual(FichaClinicaDocumento.objects.count(), 1)

        ficha.delete()

        self.assertEqual(FichaClinicaDocumento.objects.count(), 0)

    def test_the_legacy_single_document_still_exists(self):
        """The legacy column is removed in a later migration, not here."""
        ficha = self._ficha()
        ficha.documento_escaneado = SimpleUploadedFile("ficha.pdf", b"%PDF-1.4")
        ficha.save()

        self.assertTrue(ficha.documento_escaneado)
