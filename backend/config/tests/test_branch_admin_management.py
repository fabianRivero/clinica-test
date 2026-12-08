"""Tests for the branch-admin management endpoints.

Covers ``POST /api/admin/equipo/admins-sucursal/<id>/actualizar/``: the
principal administrator edits a branch admin's username, email, phone and
password from the "Gestionar admins sucursal" screen.

The contract the screens rely on:

* only the principal administrator may edit a branch admin;
* the username is validated for uniqueness (409, like the create endpoint);
* a new password replaces the old one and forces a change at the next login;
* changing the password invalidates the target user's sessions.
"""

from django.contrib.auth.hashers import check_password
from django.test import TestCase

import json

from accounts.models import Rol, Usuario
from catalogs.models import Sucursal


class BranchAdminUpdateTests(TestCase):
    URL = "/api/admin/equipo/admins-sucursal/{user_id}/actualizar/"

    def setUp(self):
        self.rol_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")
        self.rol_cliente = Rol.objects.create(rol="CLIENTE")

        self.branch = Sucursal.objects.create(
            nombre="La Paz", ciudad="La Paz", direccion="Av. Villarroel", activa=True,
            es_principal=True,
        )

        self.principal = Usuario.objects.create_user(
            username="admin.general",
            password="password123",
            primer_nombre="General",
            apellido_paterno="Admin",
            rol=self.rol_principal,
            sucursal=self.branch,
            is_staff=True,
            is_superuser=True,
        )
        self.branch_admin = Usuario.objects.create_user(
            username="admin.sucursal",
            password="password123",
            primer_nombre="Sucursal",
            apellido_paterno="Admin",
            rol=self.rol_sucursal,
            sucursal=self.branch,
            is_staff=True,
        )

    def _post(self, payload, user=None):
        self.client.force_login(user or self.principal)
        return self.client.post(
            self.URL.format(user_id=self.branch_admin.pk),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_principal_can_change_the_username(self):
        response = self._post({"username": "admin.lapaz"})

        self.assertEqual(response.status_code, 200)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.username, "admin.lapaz")

    def test_principal_can_change_email_and_phone(self):
        response = self._post({"email": "nuevo@clinic.local", "telefono": "70011111"})

        self.assertEqual(response.status_code, 200)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.email, "nuevo@clinic.local")
        self.assertEqual(self.branch_admin.telefono, "70011111")

    def test_duplicate_username_is_rejected(self):
        Usuario.objects.create_user(
            username="admin.lapaz",
            password="password123",
            primer_nombre="Otro",
            apellido_paterno="Admin",
            rol=self.rol_sucursal,
            sucursal=self.branch,
        )

        response = self._post({"username": "admin.lapaz"})

        self.assertEqual(response.status_code, 409)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.username, "admin.sucursal")

    def test_a_new_password_replaces_the_old_one_and_forces_a_change(self):
        response = self._post({"password": "clave-nueva-123"})

        self.assertEqual(response.status_code, 200)
        self.branch_admin.refresh_from_db()
        self.assertTrue(check_password("clave-nueva-123", self.branch_admin.password))
        self.assertFalse(check_password("password123", self.branch_admin.password))
        self.assertTrue(self.branch_admin.must_change_password)

    def test_an_empty_password_leaves_the_current_one(self):
        response = self._post({"password": "", "email": "a@b.local"})

        self.assertEqual(response.status_code, 200)
        self.branch_admin.refresh_from_db()
        self.assertTrue(check_password("password123", self.branch_admin.password))
        self.assertFalse(self.branch_admin.must_change_password)

    def test_changing_the_password_invalidates_the_target_sessions(self):
        self.client.force_login(self.branch_admin)
        session = self.client.session
        session_key = session.session_key
        self.assertIsNotNone(session_key)

        self._post({"password": "clave-nueva-123"})

        from django.contrib.sessions.models import Session

        self.assertFalse(Session.objects.filter(session_key=session_key).exists())

    def test_a_branch_admin_cannot_edit_another_admin(self):
        otro = Usuario.objects.create_user(
            username="admin.otro",
            password="password123",
            primer_nombre="Otro",
            apellido_paterno="Admin",
            rol=self.rol_sucursal,
            sucursal=self.branch,
        )

        response = self._post({"username": "secuestrado"}, user=otro)

        self.assertEqual(response.status_code, 403)
        self.branch_admin.refresh_from_db()
        self.assertEqual(self.branch_admin.username, "admin.sucursal")

    def test_editing_a_user_that_is_not_a_branch_admin_is_not_found(self):
        # The endpoint looks the target up by ``rol__rol="ADMIN_SUCURSAL"``.
        self.client.force_login(self.principal)
        response = self.client.post(
            self.URL.format(user_id=self.principal.pk),
            data=json.dumps({"username": "otro"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)
