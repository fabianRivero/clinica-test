import json
from unittest.mock import patch

from django.test import TestCase

from accounts.models import Rol, Usuario
from catalogs.models import Sucursal


class BranchManagementPhase2Test(TestCase):
    def setUp(self):
        self.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")
        self.sucursal = Sucursal.objects.create(nombre="Centro", ciudad="La Paz", direccion="Av", activa=True)
        self.admin_general = Usuario.objects.create_user(
            username="admin.general", password="password123", primer_nombre="Admin", apellido_paterno="General",
            rol=self.rol_admin_principal, sucursal=self.sucursal
        )
        # Admin de sucursal asignado a la sucursal del admin general para
        # que el endpoint pueda hacer el swap cuando se cree una nueva
        # sucursal usando al admin general como adminUserId.
        self.admin_sucursal_swap = Usuario.objects.create_user(
            username="admin.swap", password="password123", primer_nombre="Swap", apellido_paterno="Admin",
            rol=self.rol_admin_sucursal, sucursal=self.sucursal
        )

    def test_create_branch_requires_idempotency_key(self):
        self.client.force_login(self.admin_general)
        response = self.client.post(
            "/api/admin/sucursales/crear/",
            data=json.dumps({"nombre": "Sur", "ciudad": "Santa Cruz", "direccion": "A"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_create_branch_is_idempotent(self):
        self.client.force_login(self.admin_general)
        headers = {"HTTP_IDEMPOTENCY_KEY": "abc-1"}
        payload = {
            "nombre": "Sur",
            "ciudad": "Santa Cruz",
            "direccion": "A",
            "adminUserId": self.admin_general.id,
        }

        first = self.client.post("/api/admin/sucursales/crear/", data=json.dumps(payload), content_type="application/json", **headers)
        second = self.client.post("/api/admin/sucursales/crear/", data=json.dumps(payload), content_type="application/json", **headers)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(Sucursal.objects.filter(nombre="Sur").count(), 1)

    def test_deactivation_blocked_when_pending(self):
        """Una sucursal con pendientes operativos NO se puede desactivar.

        Contrato actual (``admin_branch_management_toggle``): el 409 trae
        ``detail`` + ``impact``, sin flag ``requiresConfirmation``. No hay
        forma de forzar la desactivacion: el admin tiene que resolver los
        pendientes primero (el frontend muestra exactamente ese mensaje).
        """
        self.client.force_login(self.admin_general)
        headers = {"HTTP_IDEMPOTENCY_KEY": "toggle-1"}
        with patch("config.api_views._branch_deactivation_impact") as mock_impact:
            mock_impact.return_value = {
                "appointments_pending": 2,
                "payments_pending": 1,
                "processes_pending": 3,
            }
            response = self.client.post(
                f"/api/admin/sucursales/{self.sucursal.id}/estado/",
                data=json.dumps({"active": False}),
                content_type="application/json",
                **headers,
            )

            self.assertEqual(response.status_code, 409)
            data = response.json()
            self.assertEqual(data["impact"]["appointments_pending"], 2)
            self.assertEqual(data["impact"]["payments_pending"], 1)
            self.assertEqual(data["impact"]["processes_pending"], 3)
            # The branch stays active.
            self.sucursal.refresh_from_db()
            self.assertTrue(self.sucursal.activa)

    def test_force_flag_does_not_bypass_the_pending_check(self):
        """``force`` ya no es un bypass: la sucursal sigue bloqueada.

        El frontend nunca envia ``force`` para esta accion (muestra el
        impacto y pide resolver los pendientes), asi que el parametro se
        acepta pero no altera la decision.
        """
        self.client.force_login(self.admin_general)
        headers = {"HTTP_IDEMPOTENCY_KEY": "toggle-2"}
        with patch("config.api_views._branch_deactivation_impact") as mock_impact:
            mock_impact.return_value = {
                "appointments_pending": 2,
                "payments_pending": 1,
                "processes_pending": 3,
            }
            response = self.client.post(
                f"/api/admin/sucursales/{self.sucursal.id}/estado/",
                data=json.dumps({"active": False, "force": True}),
                content_type="application/json",
                **headers,
            )

            self.assertEqual(response.status_code, 409)
            self.sucursal.refresh_from_db()
            self.assertTrue(self.sucursal.activa)

    def test_deactivation_impact_endpoint(self):
        self.client.force_login(self.admin_general)
        response = self.client.get(f"/api/admin/sucursales/{self.sucursal.id}/deactivation-impact/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("impact", data)
        self.assertIn("appointments_pending", data["impact"])

    def test_filters_list_by_status_city_admin_and_branch(self):
        self.client.force_login(self.admin_general)
        sur = Sucursal.objects.create(nombre="Sur", ciudad="Santa Cruz", direccion="Av 2", activa=False)
        # ``setUp`` already created the ADMIN_SUCURSAL role.
        rol_admin_sucursal, _ = Rol.objects.get_or_create(rol="ADMIN_SUCURSAL")
        Usuario.objects.create_user(
            username="admin.sur",
            password="password123",
            primer_nombre="Ana",
            apellido_paterno="Suarez",
            rol=rol_admin_sucursal,
            sucursal=sur,
        )
        response = self.client.get(
            f"/api/admin/sucursales/?status=inactive&city=Santa&admin_name=Ana&branch_id={sur.id}"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["branches"][0]["id"], sur.id)
