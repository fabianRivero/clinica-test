"""Tests for the client verification link.

Covers the admin surface (generate / inspect / regenerate) and the public
surface (inspect / approve / reject), plus the single-use guarantee and the
revocation that happens when the appointment leaves the pending state.

The link is the credential: there is no client session involved in the
public endpoints.
"""

from datetime import date, timedelta

from django.test import Client, TestCase
from django.utils import timezone

from accounts.models import Rol, Usuario
from catalogs.models import ServicioConfig, Sucursal, TipoServicio
from customers.models import Cliente
from operations.models import (
    CitaMedica,
    EnlaceVerificacionCita,
    EventoConfirmacionCita,
    Operacion,
)


class VerificationLinkTestBase(TestCase):
    """Shared fixtures: a branch, a client, an operation and an admin."""

    def setUp(self):
        self.rol_cliente = Rol.objects.create(rol="CLIENTE")
        self.rol_admin = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.sucursal = Sucursal.objects.create(nombre="Centro", activa=True)
        tipo_servicio = TipoServicio.objects.create(tipo="Consulta")
        servicio = ServicioConfig.objects.create(
            tipo_servicio=tipo_servicio,
            precio_base=100,
        )

        client_user = Usuario.objects.create_user(
            username="cliente.link",
            password="password123",
            rol=self.rol_cliente,
            sucursal=self.sucursal,
            primer_nombre="Maria",
            apellido_paterno="Perez",
        )
        self.cliente = Cliente.objects.create(
            usuario=client_user,
            sucursal_origen=self.sucursal,
            fecha_nacimiento=date(1990, 1, 1),
        )
        self.operacion = Operacion.objects.create(
            paciente=self.cliente,
            servicio_config=servicio,
            precio_total=100,
            sesiones_totales=3,
            estado=Operacion.Estado.EN_PROCESO,
        )

        self.admin_user = Usuario.objects.create_user(
            username="admin.link",
            password="password123",
            rol=self.rol_admin,
            sucursal=self.sucursal,
        )

        self.admin_http = Client()
        self.admin_http.login(username="admin.link", password="password123")
        self.public_http = Client()

    def _cita(self, estado=CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION):
        extra = {}
        if estado == CitaMedica.Estado.CONFIRMADA:
            # A CONFIRMADA cita requires a confirmation method (validated by
            # ``CitaMedica.clean``).
            extra["metodo_confirmacion"] = CitaMedica.MetodoConfirmacion.MANUAL
        return CitaMedica.objects.create(
            operacion=self.operacion,
            sucursal=self.sucursal,
            fecha_hora=timezone.now(),
            estado=estado,
            **extra,
        )


class AdminVerificationLinkTests(VerificationLinkTestBase):
    def test_admin_generates_link_for_pending_appointment(self):
        cita = self._cita()

        response = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn("enlace", body)
        enlace = body["enlace"]
        self.assertEqual(enlace["estado"], "PENDIENTE")
        self.assertTrue(enlace["path"].startswith("/verificacion/"))
        self.assertTrue(enlace["url"].endswith(enlace["path"]))
        self.assertIsNotNone(enlace["expiraEn"])
        self.assertEqual(enlace["creadoPor"], "admin.link")

        row = EnlaceVerificacionCita.objects.get(cita=cita)
        self.assertEqual(row.estado, EnlaceVerificacionCita.Estado.PENDIENTE)
        self.assertEqual(row.creado_por, self.admin_user)
        self.assertGreater(row.expira_en, timezone.now())

    def test_admin_cannot_generate_link_for_scheduled_appointment(self):
        cita = self._cita(estado=CitaMedica.Estado.PROGRAMADA)

        response = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(EnlaceVerificacionCita.objects.filter(cita=cita).exists())

    def test_admin_cannot_generate_link_for_confirmed_appointment(self):
        cita = self._cita(estado=CitaMedica.Estado.CONFIRMADA)

        response = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(EnlaceVerificacionCita.objects.filter(cita=cita).exists())

    def test_regenerating_link_revokes_the_previous_one(self):
        cita = self._cita()

        first = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        ).json()["enlace"]
        second = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        ).json()["enlace"]

        self.assertNotEqual(first["path"], second["path"])
        rows = EnlaceVerificacionCita.objects.filter(cita=cita).order_by("id")
        self.assertEqual(rows.count(), 2)
        self.assertEqual(rows[0].estado, EnlaceVerificacionCita.Estado.REVOCADO)
        self.assertEqual(rows[1].estado, EnlaceVerificacionCita.Estado.PENDIENTE)

    def test_admin_get_returns_null_when_there_is_no_link(self):
        cita = self._cita()

        response = self.admin_http.get(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["enlace"])

    def test_admin_get_returns_the_most_recent_link(self):
        cita = self._cita()
        self.admin_http.post(f"/api/admin/citas/{cita.id}/enlace-verificacion/")

        response = self.admin_http.get(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["enlace"]["estado"], "PENDIENTE")

    def test_admin_get_does_not_create_a_link(self):
        cita = self._cita()

        self.admin_http.get(f"/api/admin/citas/{cita.id}/enlace-verificacion/")

        self.assertFalse(EnlaceVerificacionCita.objects.filter(cita=cita).exists())

    def test_unauthenticated_request_returns_401(self):
        cita = self._cita()

        response = self.public_http.post(
            f"/api/admin/citas/{cita.id}/enlace-verificacion/"
        )

        self.assertEqual(response.status_code, 401)

    def test_unknown_appointment_returns_404(self):
        response = self.admin_http.post("/api/admin/citas/999999/enlace-verificacion/")

        self.assertEqual(response.status_code, 404)


class PublicVerificationLinkTests(VerificationLinkTestBase):
    def _crear_enlace(self, cita, **kwargs):
        params = {"expira_en": timezone.now() + timedelta(days=7)}
        params.update(kwargs)
        return EnlaceVerificacionCita.objects.create(cita=cita, **params)

    def test_public_get_returns_the_minimal_payload(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)

        response = self.public_http.get(f"/api/public/verificacion/{enlace.token}/")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["estado"], "PENDIENTE")
        self.assertEqual(body["cita"]["codigo"], f"CIT-{cita.pk:04d}")
        self.assertEqual(body["cita"]["paciente"], "Maria")
        self.assertEqual(body["cita"]["sucursal"], "Centro")
        self.assertTrue(body["cita"]["procedimiento"])
        # No clinical data leaks through the public payload.
        self.assertNotIn("detalles", body["cita"])
        self.assertNotIn("notas", body["cita"])
        self.assertNotIn("pagos", body["cita"])

    def test_public_get_unknown_token_returns_404(self):
        response = self.public_http.get("/api/public/verificacion/token-inexistente/")

        self.assertEqual(response.status_code, 404)

    def test_public_get_of_an_approved_link_returns_404(self):
        """A used link leads nowhere: it answers 404, like an unknown token."""
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, estado=EnlaceVerificacionCita.Estado.APROBADO
        )

        response = self.public_http.get(f"/api/public/verificacion/{enlace.token}/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["detail"], "El enlace no existe o es invalido."
        )

    def test_public_get_of_a_rejected_link_returns_404(self):
        """A rejected link leads nowhere either."""
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, estado=EnlaceVerificacionCita.Estado.RECHAZADO
        )

        response = self.public_http.get(f"/api/public/verificacion/{enlace.token}/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json()["detail"], "El enlace no existe o es invalido."
        )

    def test_public_get_of_a_revoked_link_still_explains_itself(self):
        """A revoked link is not a used one: the client still has to ask for a new one."""
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, estado=EnlaceVerificacionCita.Estado.REVOCADO
        )

        response = self.public_http.get(f"/api/public/verificacion/{enlace.token}/")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["estado"], "REVOCADO")
        self.assertTrue(body["detail"])

    def test_public_approve_confirms_the_appointment(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/aprobar/",
            content_type="application/json",
            **{"REMOTE_ADDR": "10.20.30.40"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["estado"], "APROBADO")

        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.CONFIRMADA)
        self.assertEqual(cita.metodo_confirmacion, CitaMedica.MetodoConfirmacion.ENLACE)
        self.assertEqual(cita.metodo_verificacion, CitaMedica.MetodoVerificacion.ENLACE)

        enlace.refresh_from_db()
        self.assertEqual(enlace.estado, EnlaceVerificacionCita.Estado.APROBADO)
        self.assertIsNotNone(enlace.usado_en)
        self.assertEqual(enlace.ip_origen, "10.20.30.40")

    def test_public_approve_records_the_confirmation_event(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)

        self.public_http.post(f"/api/public/verificacion/{enlace.token}/aprobar/")

        event = EventoConfirmacionCita.objects.get(cita=cita)
        self.assertEqual(event.metodo, EventoConfirmacionCita.Metodo.ENLACE)
        self.assertEqual(event.paciente, self.cliente)

    def test_public_reject_keeps_the_appointment_pending(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/rechazar/",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["estado"], "RECHAZADO")

        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION)

        enlace.refresh_from_db()
        self.assertEqual(enlace.estado, EnlaceVerificacionCita.Estado.RECHAZADO)
        self.assertIsNotNone(enlace.usado_en)

    def test_public_reject_creates_no_confirmation_event(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)

        self.public_http.post(f"/api/public/verificacion/{enlace.token}/rechazar/")

        self.assertFalse(EventoConfirmacionCita.objects.filter(cita=cita).exists())

    def test_link_is_single_use_after_approval(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)
        self.public_http.post(f"/api/public/verificacion/{enlace.token}/aprobar/")

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/rechazar/"
        )

        self.assertEqual(response.status_code, 409)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.CONFIRMADA)

    def test_link_is_single_use_after_rejection(self):
        cita = self._cita()
        enlace = self._crear_enlace(cita)
        self.public_http.post(f"/api/public/verificacion/{enlace.token}/rechazar/")

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/aprobar/"
        )

        self.assertEqual(response.status_code, 409)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION)

    def test_expired_link_cannot_be_used(self):
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, expira_en=timezone.now() - timedelta(minutes=1)
        )

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/aprobar/"
        )

        self.assertEqual(response.status_code, 409)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION)

    def test_expired_link_is_reported_as_expired(self):
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, expira_en=timezone.now() - timedelta(minutes=1)
        )

        response = self.public_http.get(f"/api/public/verificacion/{enlace.token}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["estado"], "EXPIRADO")

    def test_revoked_link_cannot_be_used(self):
        cita = self._cita()
        enlace = self._crear_enlace(
            cita, estado=EnlaceVerificacionCita.Estado.REVOCADO
        )

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/aprobar/"
        )

        self.assertEqual(response.status_code, 409)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION)

    def test_approve_fails_when_appointment_is_not_pending(self):
        cita = self._cita(estado=CitaMedica.Estado.PROGRAMADA)
        enlace = self._crear_enlace(cita)

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/aprobar/"
        )

        self.assertEqual(response.status_code, 409)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, CitaMedica.Estado.PROGRAMADA)

    def test_reject_fails_when_appointment_is_not_pending(self):
        cita = self._cita(estado=CitaMedica.Estado.PROGRAMADA)
        enlace = self._crear_enlace(cita)

        response = self.public_http.post(
            f"/api/public/verificacion/{enlace.token}/rechazar/"
        )

        self.assertEqual(response.status_code, 409)


class VerificationLinkRevocationTests(VerificationLinkTestBase):
    def test_cancelling_the_verification_revokes_the_link(self):
        cita = self._cita()
        self.admin_http.post(f"/api/admin/citas/{cita.id}/enlace-verificacion/")

        response = self.admin_http.post(
            f"/api/admin/citas/{cita.id}/cancelar-verificacion/"
        )

        self.assertEqual(response.status_code, 200)
        enlace = EnlaceVerificacionCita.objects.get(cita=cita)
        self.assertEqual(enlace.estado, EnlaceVerificacionCita.Estado.REVOCADO)

    def test_cancelling_the_appointment_revokes_the_link(self):
        # The appointment has to be PROGRAMADA for ``cancelar/`` to accept
        # it, so the link is created directly to model the "admin marked the
        # cita pending, generated the link, then moved it back" sequence.
        cita = self._cita(estado=CitaMedica.Estado.PROGRAMADA)
        EnlaceVerificacionCita.objects.create(
            cita=cita, expira_en=timezone.now() + timedelta(days=7)
        )

        response = self.admin_http.post(f"/api/admin/citas/{cita.id}/cancelar/")

        self.assertEqual(response.status_code, 200)
        enlace = EnlaceVerificacionCita.objects.get(cita=cita)
        self.assertEqual(enlace.estado, EnlaceVerificacionCita.Estado.REVOCADO)


class VerificationLinkModelTests(VerificationLinkTestBase):
    def test_appointment_saved_with_enlace_method_sets_metodo_verificacion(self):
        cita = self._cita()
        cita.estado = CitaMedica.Estado.CONFIRMADA
        cita.metodo_confirmacion = CitaMedica.MetodoConfirmacion.ENLACE
        cita.save()

        cita.refresh_from_db()
        self.assertEqual(cita.metodo_verificacion, CitaMedica.MetodoVerificacion.ENLACE)

    def test_token_is_unique_and_opaque(self):
        cita = self._cita()
        first = EnlaceVerificacionCita.objects.create(
            cita=cita, expira_en=timezone.now() + timedelta(days=7)
        )
        second = EnlaceVerificacionCita.objects.create(
            cita=cita, expira_en=timezone.now() + timedelta(days=7)
        )

        self.assertNotEqual(first.token, second.token)
        self.assertGreaterEqual(len(first.token), 40)
