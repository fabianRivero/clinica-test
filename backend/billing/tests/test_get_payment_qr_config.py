"""Tests for ``/api/admin/pagos/configuracion-qr/``.

The cobro modal for citas and cuotas needs to read the QR image so it
can surface it under the ``Método de pago`` selector when the admin
picks VIRTUAL or MIXTO. This test covers BOTH the read (GET) and the
update (POST) paths of the same URL — DRF only registers one
``@action`` per ``url_path`` so both verbs share one method that
dispatches internally.
"""

import io
import os
import tempfile
from unittest import mock

from botocore.exceptions import ClientError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings

from accounts.models import Rol, Usuario
from billing.models import ConfiguracionPagoQR
from catalogs.models import Sucursal


QR_CONFIG_URL = "/api/admin/pagos/configuracion-qr/"


class GetPaymentQrConfigTests(TestCase):
    def setUp(self):
        self.branch = Sucursal.objects.create(nombre="Sucursal QR", activa=True)
        self.other_branch = Sucursal.objects.create(
            nombre="Otra Sucursal", activa=True
        )

        rol = Rol.objects.get_or_create(rol="ADMIN_SUCURSAL")[0]
        self.admin = Usuario.objects.create_user(
            username="admin.qr",
            password="password123",
            rol=rol,
            sucursal=self.branch,
        )
        # Pre-existing config in the OTHER branch — must NOT leak across.
        ConfiguracionPagoQR.objects.create(
            sucursal=self.other_branch,
            instrucciones="No me muestres.",
        )

    def _get(self):
        client = Client()
        client.force_login(self.admin)
        return client.get(QR_CONFIG_URL)

    def test_returns_has_qr_false_when_no_config_for_branch(self):
        response = self._get()
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["paymentQrConfig"]["hasQr"], False)
        self.assertEqual(body["paymentQrConfig"]["qrImageUrl"], "")

    def test_does_not_leak_qr_from_other_branches(self):
        # Even if another branch has a ConfiguracionPagoQR, the admin
        # must only see their own branch's QR (or none).
        response = self._get()
        body = response.json()
        self.assertNotIn("No me muestres.", body["paymentQrConfig"]["instructions"])

    def _post(self, *, instructions="", file=None):
        client = Client()
        client.force_login(self.admin)
        data = {"instructions": instructions}
        files = {}
        if file is not None:
            files["qrImage"] = file
        return client.post(QR_CONFIG_URL, data, **files)


class PostPaymentQrConfigTests(TestCase):
    """The POST half of ``/api/admin/pagos/configuracion-qr/``.

    Locks the instructions field without uploading a file so we don't
    depend on the storage backend choice (Supabase vs local).
    """

    def setUp(self):
        self.branch = Sucursal.objects.create(nombre="Sucursal POST", activa=True)
        rol = Rol.objects.get_or_create(rol="ADMIN_SUCURSAL")[0]
        self.admin = Usuario.objects.create_user(
            username="admin.qr.post",
            password="password123",
            rol=rol,
            sucursal=self.branch,
        )

    def _post(self, **extra):
        client = Client()
        client.force_login(self.admin)
        data = {"instructions": "Pagos al 70000000"}
        data.update(extra)
        return client.post(QR_CONFIG_URL, data)

    def test_post_creates_config_with_instructions(self):
        response = self._post(instructions="Nuevo texto")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["paymentQrConfig"]["instructions"], "Nuevo texto")
        self.assertEqual(ConfiguracionPagoQR.objects.filter(sucursal=self.branch).count(), 1)

    def test_post_with_qr_image_marks_has_qr_true(self):
        qr = SimpleUploadedFile("qr.png", b"%PNG-fake", content_type="image/png")
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir):
                response = self._post(qrImage=qr)
        self.assertEqual(response.status_code, 200, response.content)
        self.config = ConfiguracionPagoQR.objects.get(sucursal=self.branch)
        self.assertTrue(self.config.imagen_qr)


class _FakeS3Client:
    """In-memory S3 stand-in capturing put_object / head_object / delete_object."""

    def __init__(self):
        self.objects = {}
        self.put_calls = []
        self.delete_calls = []

    def put_object(self, *, Bucket, Key, Body, **kwargs):
        self.put_calls.append({"Bucket": Bucket, "Key": Key, "Body": Body, **kwargs})
        self.objects[(Bucket, Key)] = Body

    def head_object(self, *, Bucket, Key, **_kwargs):
        if (Bucket, Key) not in self.objects:
            raise ClientError(
                error_response={
                    "Error": {"Code": "NoSuchKey"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                operation_name="HeadObject",
            )
        return {"ContentLength": len(self.objects[(Bucket, Key)])}

    def get_object(self, *, Bucket, Key, **_kwargs):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def delete_object(self, *, Bucket, Key, **_kwargs):
        self.delete_calls.append({"Bucket": Bucket, "Key": Key})
        self.objects.pop((Bucket, Key), None)


class PostPaymentQrConfigS3Tests(TestCase):
    """Regression tests for QR upload under ``Boto3Storage`` (S3)."""

    def setUp(self):
        self.branch = Sucursal.objects.create(nombre="Sucursal S3", activa=True)
        rol = Rol.objects.get_or_create(rol="ADMIN_SUCURSAL")[0]
        self.admin = Usuario.objects.create_user(
            username="admin.qr.s3",
            password="password123",
            rol=rol,
            sucursal=self.branch,
        )
        self.fake_s3 = _FakeS3Client()

    def _s3_override(self):
        return override_settings(
            STORAGES={
                "default": {"BACKEND": "config.storage_backends.Boto3Storage"},
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
                },
            }
        )

    def test_s3_upload_writes_real_bytes_once_without_zero_byte_overwrite(self):
        payload = b"\x89PNG\r\n\x1a\nfake-qr-image-bytes"
        qr = SimpleUploadedFile("branch qr.png", payload, content_type="image/png")

        client = Client()
        client.force_login(self.admin)

        with (
            mock.patch.dict(
                os.environ,
                {
                    "STORAGE_PROVIDER": "s3",
                    "AWS_STORAGE_BUCKET_NAME": "clinic-prod-bucket",
                },
            ),
            mock.patch(
                "config.storage_backends.boto3.client",
                return_value=self.fake_s3,
            ),
            self._s3_override(),
        ):
            response = client.post(
                QR_CONFIG_URL,
                {"instructions": "Pagar por QR", "qrImage": qr},
            )

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        key = body["paymentQrConfig"]["qrImageUrl"]
        self.assertTrue(key.startswith("pagos_qr/"))
        self.assertTrue(key.endswith("/branch_qr.png"))

        # Must upload exactly once via Boto3Storage with the full payload (never b"").
        self.assertEqual(len(self.fake_s3.put_calls), 1)
        self.assertEqual(self.fake_s3.put_calls[0]["Bucket"], "clinic-prod-bucket")
        self.assertEqual(self.fake_s3.put_calls[0]["Key"], key)
        self.assertEqual(self.fake_s3.put_calls[0]["Body"], payload)
        self.assertEqual(self.fake_s3.objects[("clinic-prod-bucket", key)], payload)

    def test_s3_upload_strips_nested_and_windows_paths_and_replaces_old_qr(self):
        first_payload = b"first-qr-bytes"
        second_payload = b"second-qr-bytes"
        first_qr = SimpleUploadedFile(
            "pagos_qr/2026/06/mi qr.webp", first_payload, content_type="image/webp"
        )
        second_qr = SimpleUploadedFile(
            "C:\\fakepath\\mi qr.webp", second_payload, content_type="image/webp"
        )

        client = Client()
        client.force_login(self.admin)

        with (
            mock.patch.dict(
                os.environ,
                {
                    "STORAGE_PROVIDER": "s3",
                    "AWS_STORAGE_BUCKET_NAME": "clinic-prod-bucket",
                },
            ),
            mock.patch(
                "config.storage_backends.boto3.client",
                return_value=self.fake_s3,
            ),
            self._s3_override(),
        ):
            r1 = client.post(QR_CONFIG_URL, {"instructions": "v1", "qrImage": first_qr})
            r2 = client.post(QR_CONFIG_URL, {"instructions": "v2", "qrImage": second_qr})

        self.assertEqual(r1.status_code, 200, r1.content)
        self.assertEqual(r2.status_code, 200, r2.content)

        first_key = r1.json()["paymentQrConfig"]["qrImageUrl"]
        second_key = r2.json()["paymentQrConfig"]["qrImageUrl"]
        self.assertTrue(first_key.endswith("/mi_qr.webp"))
        self.assertNotIn("2026/06", first_key.split("pagos_qr/", 1)[1].split("/", 2)[-1])
        self.assertNotIn("\\", second_key)
        self.assertNotIn("fakepath", second_key)

        # Old object deleted on replacement; new key retains real bytes.
        self.assertNotIn(("clinic-prod-bucket", first_key), self.fake_s3.objects)
        self.assertEqual(
            self.fake_s3.objects[("clinic-prod-bucket", second_key)],
            second_payload,
        )

    def test_legacy_supabase_env_value_never_triggers_legacy_http_upload(self):
        qr = SimpleUploadedFile("qr.png", b"valid-bytes", content_type="image/png")
        client = Client()
        client.force_login(self.admin)

        with (
            tempfile.TemporaryDirectory() as media_dir,
            override_settings(MEDIA_ROOT=media_dir),
            mock.patch.dict(
                os.environ,
                {
                    "STORAGE_PROVIDER": "supabase",
                    "SUPABASE_URL": "https://legacy.supabase.invalid",
                    "SUPABASE_KEY": "legacy-key",
                    "SUPABASE_BUCKET": "legacy-bucket",
                },
            ),
            mock.patch("requests.put") as mock_requests_put,
        ):
            response = client.post(
                QR_CONFIG_URL,
                {"instructions": "Legacy env ignored", "qrImage": qr},
            )

        self.assertEqual(response.status_code, 200, response.content)
        mock_requests_put.assert_not_called()