import json

from django.test import TestCase
from django.test import Client

from accounts.models import Rol, Usuario
from catalogs.models import Sucursal


class BranchManagementPhase1Test(TestCase):
    def setUp(self):
        self.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")
        self.rol_trabajador = Rol.objects.create(rol="TRABAJADOR")

        self.sucursal_activa = Sucursal.objects.create(nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True)
        self.sucursal_inactiva = Sucursal.objects.create(nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=False)

        self.admin_general = Usuario.objects.create_user(
            username="admin.general", password="password123", primer_nombre="Admin", apellido_paterno="General",
            rol=self.rol_admin_principal, sucursal=self.sucursal_activa
        )
        self.admin_sucursal = Usuario.objects.create_user(
            username="admin.sucursal", password="password123", primer_nombre="Admin", apellido_paterno="Sucursal",
            rol=self.rol_admin_sucursal, sucursal=self.sucursal_activa
        )
        self.admin_sucursal_nuevo = Usuario.objects.create_user(
            username="admin.sucursal.2", password="password123", primer_nombre="Nuevo", apellido_paterno="Admin",
            rol=self.rol_admin_sucursal, sucursal=self.sucursal_inactiva
        )
        self.trabajador = Usuario.objects.create_user(
            username="trabajador", password="password123", primer_nombre="Trab", apellido_paterno="Uno",
            rol=self.rol_trabajador, sucursal=self.sucursal_activa
        )

    def test_only_main_admin_can_create_branch(self):
        self.client.force_login(self.admin_sucursal)
        response = self.client.post(
            "/api/admin/sucursales/crear/",
            data=json.dumps(
                {
                    "nombre": "Sur",
                    "ciudad": "Santa Cruz",
                    "direccion": "Av. 3",
                    "adminUserId": self.admin_sucursal.id,
                }
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="phase1-create-non-main",
        )
        self.assertEqual(response.status_code, 403)

        # Move the candidate admin off the inactive branch so the
        # endpoint does not reject the assignment for orphaning it.
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["sucursal", "updated_at"])

        self.client.force_login(self.admin_general)
        ok = self.client.post(
            "/api/admin/sucursales/crear/",
            data=json.dumps(
                {
                    "nombre": "Sur",
                    "ciudad": "Santa Cruz",
                    "direccion": "Av. 3",
                    "adminUserId": self.admin_sucursal_nuevo.id,
                }
            ),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="phase1-create-main",
        )
        self.assertEqual(ok.status_code, 201)
        self.admin_sucursal_nuevo.refresh_from_db()
        self.assertEqual(self.admin_sucursal_nuevo.sucursal.nombre, "Sur")

    def test_soft_disable_toggle(self):
        self.client.force_login(self.admin_general)
        response = self.client.post(
            f"/api/admin/sucursales/{self.sucursal_activa.id}/estado/",
            data=json.dumps({"active": False}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="phase1-toggle",
        )
        self.assertEqual(response.status_code, 200)
        self.sucursal_activa.refresh_from_db()
        self.assertFalse(self.sucursal_activa.activa)

    def test_cannot_leave_branch_without_admin(self):
        self.client.force_login(self.admin_general)
        response = self.client.post(
            f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
            data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Usuario.objects.filter(sucursal=self.sucursal_activa, rol__rol="ADMIN_SUCURSAL", is_active=True).exists()
        )

    def test_replace_with_inactive_admin_activates_new_and_inactivates_current(self):
        # The ``replace_with_inactive`` mode only applies to branches with
        # NO active main admin: while a main admin holds the branch, the
        # endpoint refuses to promote an inactive admin (409). Move the main
        # admin off the branch to exercise the replace mode.
        self.admin_general.sucursal = None
        self.admin_general.save(update_fields=["sucursal", "updated_at"])

        self.admin_sucursal_nuevo.is_active = False
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["is_active", "sucursal", "updated_at"])

        requester = Client()
        requester.force_login(self.admin_general)
        current_admin_client = Client()
        current_admin_client.force_login(self.admin_sucursal)
        inactive_new_admin_client = Client()
        inactive_new_admin_client.force_login(self.admin_sucursal_nuevo)

        with self.captureOnCommitCallbacks(execute=True):
            response = requester.post(
                f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
                data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY="phase1-change-inactive",
            )
        self.assertEqual(response.status_code, 200)

        self.admin_sucursal.refresh_from_db()
        self.admin_sucursal_nuevo.refresh_from_db()
        self.assertFalse(self.admin_sucursal.is_active)
        self.assertIsNone(self.admin_sucursal.sucursal_id)
        self.assertTrue(self.admin_sucursal_nuevo.is_active)
        self.assertEqual(self.admin_sucursal_nuevo.sucursal_id, self.sucursal_activa.id)
        self.assertEqual(current_admin_client.get("/api/auth/me/").status_code, 401)
        self.assertEqual(inactive_new_admin_client.get("/api/auth/me/").status_code, 401)

    def test_replace_with_inactive_admin_is_refused_while_main_admin_holds_branch(self):
        """Con un admin principal activo en la sucursal, promover un admin
        de sucursal inactivo se rechaza con 409.

        ``admin_branch_management_change_admin`` solo permite el modo
        ``replace_with_inactive`` cuando la sucursal NO tiene un admin
        principal activo; en ese caso responde 409 para no dejar la
        sucursal sin administracion real.
        """
        self.admin_sucursal_nuevo.is_active = False
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["is_active", "sucursal", "updated_at"])

        requester = Client()
        requester.force_login(self.admin_general)

        response = requester.post(
            f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
            data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="phase1-change-inactive-blocked",
        )
        self.assertEqual(response.status_code, 409)
        self.admin_sucursal_nuevo.refresh_from_db()
        self.assertFalse(self.admin_sucursal_nuevo.is_active)
        self.assertIsNone(self.admin_sucursal_nuevo.sucursal_id)

    def test_swap_admins_between_branches(self):
        """El intercambio mueve al ADMIN PRINCIPAL a la sucursal del admin
        de sucursal seleccionado, y el nuevo admin toma la sucursal destino.

        El swap no afecta a otros admins de sucursal de la sede: el
        ``swap_with_main_admin`` intercambia el admin principal con el
        admin seleccionado.
        """
        requester = Client()
        requester.force_login(self.admin_general)
        new_admin_client = Client()
        new_admin_client.force_login(self.admin_sucursal_nuevo)

        with self.captureOnCommitCallbacks(execute=True):
            response = requester.post(
                f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
                data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY="phase1-change-swap",
            )
        self.assertEqual(response.status_code, 200)

        self.admin_general.refresh_from_db()
        self.admin_sucursal_nuevo.refresh_from_db()
        self.admin_sucursal.refresh_from_db()
        # The new branch admin takes the destination branch...
        self.assertEqual(self.admin_sucursal_nuevo.sucursal_id, self.sucursal_activa.id)
        # ...and the main admin moves to the branch the new admin came from.
        self.assertEqual(self.admin_general.sucursal_id, self.sucursal_inactiva.id)
        # The other branch admin of the destination is untouched.
        self.assertEqual(self.admin_sucursal.sucursal_id, self.sucursal_activa.id)
        self.assertEqual(requester.get("/api/auth/me/").status_code, 401)
        self.assertEqual(new_admin_client.get("/api/auth/me/").status_code, 401)

    def test_assign_unassigned_branch_admin_releases_main_admin(self):
        """Cuando la sucursal esta bajo admin principal y se le asigna un
        admin de sucursal activo pero sin sucursal, el admin principal sale
        sin sucursal y el nuevo admin toma la sucursal destino. Esto cubre
        el flujo ``assign_release_main_admin``.
        """
        self.admin_general.sucursal = self.sucursal_activa
        self.admin_general.is_active = True
        self.admin_general.save(update_fields=["sucursal", "is_active", "updated_at"])
        self.admin_sucursal_nuevo.is_active = True
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["is_active", "sucursal", "updated_at"])

        requester = Client()
        requester.force_login(self.admin_general)
        new_admin_client = Client()
        new_admin_client.force_login(self.admin_sucursal_nuevo)

        with self.captureOnCommitCallbacks(execute=True):
            response = requester.post(
                f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
                data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY="phase1-change-main-admin-release",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json().get("mode"), "assign_release_main_admin")

        self.admin_general.refresh_from_db()
        self.admin_sucursal_nuevo.refresh_from_db()
        # El admin principal queda sin sucursal pero sigue activo.
        self.assertTrue(self.admin_general.is_active)
        self.assertIsNone(self.admin_general.sucursal_id)
        # El nuevo admin toma la sucursal destino.
        self.assertTrue(self.admin_sucursal_nuevo.is_active)
        self.assertEqual(self.admin_sucursal_nuevo.sucursal_id, self.sucursal_activa.id)
        # Las sesiones invalidadas sacan al admin principal y al nuevo admin.
        self.assertEqual(requester.get("/api/auth/me/").status_code, 401)
        self.assertEqual(new_admin_client.get("/api/auth/me/").status_code, 401)

    def test_cannot_assign_inactive_branch_admin_when_main_admin_assigned(self):
        """Si el admin seleccionado esta INACTIVO (no solo sin sucursal),
        el endpoint sigue rechazando la operacion: solo se acepta un admin
        activo (con o sin sucursal).
        """
        self.admin_general.sucursal = self.sucursal_activa
        self.admin_general.is_active = True
        self.admin_general.save(update_fields=["sucursal", "is_active", "updated_at"])
        self.admin_sucursal_nuevo.is_active = False
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["is_active", "sucursal", "updated_at"])

        self.client.force_login(self.admin_general)
        response = self.client.post(
            f"/api/admin/sucursales/{self.sucursal_activa.id}/cambiar-admin/",
            data=json.dumps({"newAdminUserId": self.admin_sucursal_nuevo.id}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="phase1-change-main-admin-conflict",
        )
        self.assertEqual(response.status_code, 409)
        # El admin principal sigue asignado a la sucursal.
        self.admin_general.refresh_from_db()
        self.assertEqual(self.admin_general.sucursal_id, self.sucursal_activa.id)

    def test_inactive_branch_admin_is_blocked(self):
        self.admin_sucursal.sucursal = self.sucursal_inactiva
        self.admin_sucursal.save(update_fields=["sucursal", "updated_at"])

        self.client.force_login(self.admin_sucursal)
        response = self.client.get("/api/admin/disponibilidad/sucursales/")
        self.assertEqual(response.status_code, 403)

    def test_branch_create_wizard_can_finalize_with_existing_inactive_admin(self):
        self.admin_sucursal_nuevo.is_active = False
        self.admin_sucursal_nuevo.sucursal = None
        self.admin_sucursal_nuevo.save(update_fields=["is_active", "sucursal", "updated_at"])

        self.client.force_login(self.admin_general)
        init_response = self.client.post("/api/admin/sucursales/wizard/inicializar/", content_type="application/json")
        self.assertEqual(init_response.status_code, 200)

        step1_response = self.client.post(
            "/api/admin/sucursales/wizard/paso-1/",
            data=json.dumps({"nombre": "Sur", "ciudad": "Santa Cruz", "direccion": "Av. 3"}),
            content_type="application/json",
        )
        self.assertEqual(step1_response.status_code, 200)

        step2_response = self.client.post(
            "/api/admin/sucursales/wizard/paso-2/",
            data=json.dumps({"mode": "existing_inactive", "adminUserId": self.admin_sucursal_nuevo.id}),
            content_type="application/json",
        )
        self.assertEqual(step2_response.status_code, 200)

        final_response = self.client.post(
            "/api/admin/sucursales/wizard/finalizar/",
            data=json.dumps({"codigo": "KIOSKO-TEST-SUR", "nombre": "Tablet Sur", "clave": "tablet-sur-123"}),
            content_type="application/json",
        )
        self.assertEqual(final_response.status_code, 201)
