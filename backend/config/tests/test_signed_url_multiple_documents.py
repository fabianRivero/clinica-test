"""Tests for the signed URL of every document of a medical record.

A ficha can carry several documents; each one has to be downloadable with
its own signed URL, and the branch isolation must keep working for the
extra ones (a document that belongs to another branch stays denied).
"""

from decimal import Decimal

from unittest import mock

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


class _FakeS3Client:
    """A stand-in for boto3's client.

    The storage renames the uploaded file (a random suffix is added), so the
    fake accepts any key under the medical-record prefix.
    """

    def __init__(self):
        self.presign_calls = []
        # Las claves que el bucket realmente tiene. El storage renombra el
        # archivo al subirlo, asi que el fake no puede hardcodearlas: se
        # registran desde los documentos creados.
        self.known = set()

    def _exists(self, Bucket, Key):
        return Bucket == "test-bucket" and Key in self.known

    def exists(self, Bucket, Key):
        return self._exists(Bucket, Key)

    def head_object(self, Bucket, Key):
        if not self._exists(Bucket, Key):
            from botocore.exceptions import ClientError

            raise ClientError(
                {"Error": {"Code": "404", "Message": "Not Found"}},
                "HeadObject",
            )
        return {"ContentLength": 10}

    def generate_presigned_url(self, ClientMethod, Params=None, ExpiresIn=900, **kwargs):
        # La firma real de boto3 v3: el metodo va por nombre y el bucket y
        # la clave van en ``Params``.
        params = Params or {}
        bucket = params.get("Bucket")
        key = params.get("Key")
        self.presign_calls.append((bucket, key))
        return f"https://{bucket}.s3.sa-east-1.amazonaws.com/{key}?signature=fake"

    def get_object(self, Bucket, Key):
        class _Body:
            def read(self):
                return b"contenido"

        return {"Body": _Body()}


class SignedUrlMultipleDocumentsTests(TestCase):
    """The signed-url endpoint resolves the documents of a ficha."""

    def setUp(self):
        # El endpoint construye un Boto3Storage por peticion: se parchea
        # la fabrica de clientes para no tocar la red.
        import os

        self.fake_client = _FakeS3Client()
        bucket_patcher = mock.patch.dict(
            os.environ,
            {
                "AWS_STORAGE_BUCKET_NAME": "test-bucket",
                "STORAGE_PROVIDER": "s3",
                "AWS_S3_REGION_NAME": "sa-east-1",
                "AWS_S3_ENDPOINT_URL": "",
            },
        )
        bucket_patcher.start()
        self.addCleanup(bucket_patcher.stop)
        client_patcher = mock.patch(
            "config.storage_backends.boto3.client", return_value=self.fake_client
        )
        client_patcher.start()
        self.addCleanup(client_patcher.stop)

        rol_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        rol_cliente = Rol.objects.create(rol="CLIENTE")
        self.branch_a = _sucursal("La Paz")
        self.branch_b = _sucursal("Santa Cruz")

        self.principal = Usuario.objects.create_user(
            username="admin.principal",
            password="x",
            primer_nombre="Admin",
            rol=rol_principal,
            sucursal=self.branch_a,
            is_staff=True,
            is_superuser=True,
        )
        self.cliente = Usuario.objects.create_user(
            username="cli.firma",
            password="x",
            primer_nombre="Cli",
            rol=rol_cliente,
            sucursal=self.branch_a,
        )
        self.cliente_profile = Cliente.objects.create(
            usuario=self.cliente,
            sucursal_origen=self.branch_a,
            fecha_nacimiento=_fecha(),
        )

        tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser")
        proc = ProcEstetico.objects.create(tipo_p_estetico=tipo_proc, proceso="Depilacion")
        servicio = ServicioConfig.objects.create(
            tipo_servicio=TipoServicio.objects.create(tipo="Tratamiento estetico"),
            proc_estetico=proc,
            precio_base="100.00",
        )
        self.operacion = Operacion.objects.create(
            paciente=self.cliente_profile,
            servicio_config=servicio,
            precio_total=Decimal("100.00"),
        )
        self.ficha = FichaClinica.objects.create(operacion=self.operacion)
        self.primer = self.ficha.documentos.create(
            archivo=SimpleUploadedFile("consentimiento.pdf", b"%PDF-1.4"), orden=1
        )
        self.segundo = self.ficha.documentos.create(
            archivo=SimpleUploadedFile("analisis.jpg", b"\xff\xd8\xff"), orden=2
        )
        # El bucket "tiene" los dos documentos de la ficha.
        self.fake_client.known.update(
            {self.primer.archivo.name, self.segundo.archivo.name}
        )

    def _signed(self, path, user):
        self.client.force_login(user)
        return self.client.get("/api/media/signed-url/", {"path": path})

    def test_the_first_document_is_authorized(self):
        response = self._signed(self.primer.archivo.name, self.principal)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn(self.primer.archivo.name, response.json()["url"])

    def test_the_second_document_is_authorized(self):
        """The document that the single field could not hold."""
        response = self._signed(self.segundo.archivo.name, self.principal)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn(self.segundo.archivo.name, response.json()["url"])

    def test_the_client_can_sign_its_own_document(self):
        response = self._signed(self.segundo.archivo.name, self.cliente)

        self.assertEqual(response.status_code, 200, response.content)

    def test_an_unknown_document_is_denied(self):
        response = self._signed("fichas_clinicas/2026/10/inexistente.pdf", self.principal)

        self.assertIn(response.status_code, (403, 404))

    def test_the_admin_of_another_branch_cannot_sign_the_document(self):
        """El aislamiento por sucursal sigue valiendo para los documentos
        nuevos: un admin de Santa Cruz no firma la ficha de La Paz."""
        rol_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")
        admin_sucursal = Usuario.objects.create_user(
            username="admin.sucursal.b",
            password="x",
            primer_nombre="Admin",
            rol=rol_sucursal,
            sucursal=self.branch_b,
        )

        response = self._signed(self.segundo.archivo.name, admin_sucursal)

        self.assertIn(response.status_code, (403, 404))


def _sucursal(nombre):
    from catalogs.models import Sucursal

    return Sucursal.objects.create(nombre=nombre, es_principal=nombre == "La Paz")


def _fecha():
    from datetime import date

    return date(1990, 1, 1)
