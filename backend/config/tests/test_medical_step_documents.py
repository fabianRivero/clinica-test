"""Tests for the multiple documents of the medical record.

The wizard used to send a single file (``documento_escaneado``); it now
sends one entry per file under ``documentos``, and a record can carry up to
five of them.
"""

import json
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import Rol, Usuario
from catalogs.models import (
    GradoDeshidratacion,
    GrosorPiel,
    ProcEstetico,
    ProcEsteticosTipo,
    ServicioConfig,
    TipoPiel,
    TipoServicio,
)
from clinical.models import FichaClinica
from customers.models import Cliente
from operations.models import Operacion
from config.prospect_conversion_views import (
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_FILES,
    _adjuntar_documentos_a_ficha,
    _get_document_files,
    _limpiar_documentos_del_borrador,
    _validate_document_files,
)
from customers.models import Prospecto, ProspectoConversionBorrador


class DocumentFilesHelpersTests(TestCase):
    def _file(self, name="ficha.pdf", size=10):
        return SimpleUploadedFile(name, b"x" * size, content_type="application/pdf")

    def test_the_limit_is_five_documents(self):
        documents = [self._file(f"doc{i}.pdf") for i in range(MAX_DOCUMENT_FILES)]

        self.assertIsNone(_validate_document_files(documents))

    def test_a_sixth_document_is_rejected(self):
        documents = [
            self._file(f"doc{i}.pdf") for i in range(MAX_DOCUMENT_FILES + 1)
        ]

        error = _validate_document_files(documents)

        self.assertIsNotNone(error)
        self.assertEqual(error.status_code, 400)

    def test_a_wrong_format_is_rejected(self):
        error = _validate_document_files([self._file("hoja.xlsx")])

        self.assertIsNotNone(error)
        self.assertEqual(error.status_code, 400)

    def test_a_too_big_document_is_rejected(self):
        error = _validate_document_files([self._file("grande.pdf", MAX_DOCUMENT_BYTES + 1)])

        self.assertIsNotNone(error)
        self.assertEqual(error.status_code, 400)

    def test_the_documents_of_the_draft_are_recovered(self):
        from django.http import QueryDict

        borrador = ProspectoConversionBorrador.objects.create()
        row = borrador.documentos.create(
            archivo=SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4")
        )

        class _Request:
            FILES = QueryDict(mutable=True)

        documents, error = _get_document_files(_Request(), draft=borrador)

        self.assertIsNone(error)
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0].name, row.archivo.name)


class MedicalStepMultipleDocumentsTests(TestCase):
    """The step 3 endpoint stores every uploaded document in the draft."""

    def setUp(self):
        rol = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.admin = Usuario.objects.create_user(
            username="admin.multi",
            password="x",
            primer_nombre="Admin",
            rol=rol,
            is_staff=True,
            is_superuser=True,
        )
        tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser")
        proc = ProcEstetico.objects.create(tipo_p_estetico=tipo_proc, proceso="Depilacion")
        self.servicio = ServicioConfig.objects.create(
            tipo_servicio=TipoServicio.objects.create(tipo="Tratamiento estetico"),
            proc_estetico=proc,
            precio_base="100.00",
        )
        self.prospecto = Prospecto.objects.create(
            primer_nombre="Ana", apellido_paterno="Prueba"
        )
        # Los catalogos por defecto que usa el paso 3 cuando el profesional
        # no elige nada.
        TipoPiel.objects.get_or_create(nombre="Piel normal", defaults={"orden": 1})
        GradoDeshidratacion.objects.get_or_create(nombre="Leve", defaults={"orden": 1})
        GrosorPiel.objects.get_or_create(nombre="Media", defaults={"orden": 1})
        self.borrador = ProspectoConversionBorrador.objects.create(
            prospecto=self.prospecto,
            iniciado_por=self.admin,
            paso_operacion_completado=True,
            paso_usuario_completado=True,
            datos_operacion={"serviceConfigId": self.servicio.pk},
        )
        self.client.force_login(self.admin)

    def _post(self, files):
        # El cliente de Django no admite claves repetidas (su encoder exige
        # un dict), asi que el multipart se arma a mano: es la unica forma
        # de probar lo que viaja de verdad: varios archivos con la misma clave.
        boundary = "----clinica-test-boundary"
        parts = []
        payload = json.dumps({"fechaFicha": "2026-01-01"})
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="payload"\r\n\r\n{payload}\r\n'.encode()
        )
        for uploaded in files:
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="documentos"; '
                f'filename="{uploaded.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            )
            parts.append(uploaded.read())
            parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        return self.client.post(
            f"/api/admin/prospectos/{self.prospecto.pk}/conversion/paso-3/",
            data=body,
            content_type=f"multipart/form-data; boundary={boundary}",
        )

    def test_the_step_keeps_every_uploaded_document(self):
        response = self._post(
            [
                SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4"),
                SimpleUploadedFile("analisis.jpg", b"\xff\xd8\xff"),
            ]
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.borrador.documentos.count(), 2)
        self.assertEqual(
            [
                row.archivo.name.rsplit("/", 1)[-1][:3]
                for row in self.borrador.documentos.order_by("orden")
            ],
            ["con", "ana"],
        )

    def test_a_sixth_document_is_rejected(self):
        response = self._post(
            [
                SimpleUploadedFile(f"doc{i}.pdf", b"%PDF-1.4")
                for i in range(MAX_DOCUMENT_FILES + 1)
            ]
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.borrador.documentos.count(), 0)

    def test_a_wrong_format_is_rejected(self):
        response = self._post([SimpleUploadedFile("hoja.xlsx", b"contenido")])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.borrador.documentos.count(), 0)

    def test_the_legacy_single_file_key_still_works(self):
        response = self.client.post(
            f"/api/admin/prospectos/{self.prospecto.pk}/conversion/paso-3/",
            data={
                "payload": json.dumps({"fechaFicha": "2026-01-01"}),
                "documentoFicha": SimpleUploadedFile("ficha.pdf", b"%PDF-1.4"),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.borrador.documentos.count(), 1)

    def test_resaving_the_step_leaves_no_orphan_file(self):
        """Los documentos que se reemplazan no quedan en el bucket."""
        self._post([SimpleUploadedFile("primero.pdf", b"%PDF-1.4")])
        nombre_viejo = self.borrador.documentos.first().archivo.name
        almacenamiento = self.borrador.documentos.first().archivo.storage

        self._post([SimpleUploadedFile("segundo.pdf", b"%PDF-1.4")])

        self.assertEqual(self.borrador.documentos.count(), 1)
        self.assertFalse(
            almacenamiento.exists(nombre_viejo),
            "the replaced document must not stay in the bucket",
        )

    def test_the_draft_returns_its_documents(self):
        """El borrador los lista para que el frontend los recupere."""
        self._post([SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4")])

        response = self.client.get(
            f"/api/admin/prospectos/{self.prospecto.pk}/conversion/"
        )

        self.assertEqual(response.status_code, 200)
        documents = response.json()["draft"]["documents"]
        self.assertEqual(len(documents), 1)
        self.assertTrue(documents[0]["name"].startswith("consentimiento"))
        self.assertTrue(documents[0]["url"].startswith("conversiones/borradores/"))
        self.assertTrue(documents[0]["id"])

    def test_the_draft_document_is_served_by_the_backend(self):
        """El archivo se descarga por el backend (el bucket no es cross-origin)."""
        self._post([SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4")])
        documento_id = self.borrador.documentos.first().pk

        response = self.client.get(
            f"/api/admin/borradores/documentos/{documento_id}/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("consentimiento", response["Content-Disposition"])
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4")

    def test_an_unknown_draft_document_is_not_found(self):
        response = self.client.get("/api/admin/borradores/documentos/999999/")

        self.assertEqual(response.status_code, 404)


class DraftDocumentsIntoTheRecordTests(TestCase):
    """A document kept in the draft ends up in the record's own folder.

    The wizard keeps the uploaded files in the draft so a tab closed
    overnight can recover them. When the conversion closes, those files
    belong to the medical record: filed under the record's prefix, not
    under the conversion's.
    """

    def setUp(self):
        rol = Rol.objects.create(rol="CLIENTE")
        usuario = Usuario.objects.create_user(
            username="cli.docs",
            password="x",
            primer_nombre="Cli",
            rol=rol,
        )
        cliente = Cliente.objects.create(
            usuario=usuario, fecha_nacimiento=date(1990, 1, 1)
        )
        tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser")
        proc = ProcEstetico.objects.create(
            tipo_p_estetico=tipo_proc, proceso="Depilacion"
        )
        servicio = ServicioConfig.objects.create(
            tipo_servicio=TipoServicio.objects.create(tipo="Tratamiento estetico"),
            proc_estetico=proc,
            precio_base=Decimal("100.00"),
        )
        self.operacion = Operacion.objects.create(
            paciente=cliente,
            servicio_config=servicio,
            precio_total=Decimal("100.00"),
        )
        self.borrador = ProspectoConversionBorrador.objects.create()
        self.fila = self.borrador.documentos.create(
            archivo=SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4")
        )

    def _ficha(self):
        return FichaClinica.objects.create(operacion=self.operacion)

    def test_the_document_is_copied_into_the_record_folder(self):
        ficha = self._ficha()

        _adjuntar_documentos_a_ficha(ficha, [self.fila.archivo])

        documentos = list(ficha.documentos.all())
        self.assertEqual(len(documentos), 1)
        self.assertTrue(
            documentos[0].archivo.name.startswith("fichas_clinicas/"),
            f"the document must live in the record's folder, not in the "
            f"draft's: {documentos[0].archivo.name}",
        )
        self.assertEqual(documentos[0].archivo.read(), b"%PDF-1.4")

    def test_the_draft_documents_are_cleaned_up(self):
        """The record owns the documents; the draft's copies are garbage."""
        ficha = self._ficha()
        _adjuntar_documentos_a_ficha(ficha, [self.fila.archivo])
        nombre_viejo = self.fila.archivo.name
        almacenamiento = self.fila.archivo.storage

        _limpiar_documentos_del_borrador(self.borrador)

        self.assertEqual(self.borrador.documentos.count(), 0)
        self.assertFalse(
            almacenamiento.exists(nombre_viejo),
            "the draft's copy must not stay in the bucket",
        )

    def test_a_document_sent_with_the_request_lands_in_the_record_folder(self):
        ficha = self._ficha()
        subido = SimpleUploadedFile("analisis.jpg", b"\xff\xd8\xff")

        _adjuntar_documentos_a_ficha(ficha, [subido])

        documentos = list(ficha.documentos.all())
        self.assertEqual(len(documentos), 1)
        self.assertTrue(documentos[0].archivo.name.startswith("fichas_clinicas/"))
