"""Coverage for the Django admin registrations.

Two things are worth locking down here:

1. The operational models that had no back-office view are registered.
2. The models that hold credentials are NEVER registered, and the audit
   trails stay append-only. A future refactor that registers
   ``AgentToken`` (it can decrypt the agent bearer token) or
   ``EnlaceVerificacionCita`` (its token is the biometric magic link)
   would leak a credential, so it is asserted explicitly.
"""

from django.contrib import admin
from django.test import RequestFactory, TestCase

from accounts.models import Rol, Usuario
from biometric.models import AgentToken
from catalogs.models import Sucursal
from notifications.models import Notification, NotificationReadAudit, Ticket
from operations.models import (
    AgendaHabitualEspecialista,
    BranchAdminAuditLog,
    CitaMaquinaria,
    EnlaceVerificacionCita,
    TabletKiosko,
)
from backups.models import BackupAuditLog


class DjangoAdminRegistrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        cls.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")

        cls.sucursal_centro = Sucursal.objects.create(
            nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True
        )
        cls.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )

        cls.admin_general = Usuario.objects.create_user(
            username="admin.general.django",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="General",
            rol=cls.rol_admin_principal,
            sucursal=cls.sucursal_centro,
        )
        cls.admin_centro = Usuario.objects.create_user(
            username="admin.centro.django",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Centro",
            rol=cls.rol_admin_sucursal,
            sucursal=cls.sucursal_centro,
        )

        cls.kiosko_centro = TabletKiosko.objects.create(
            codigo="KIOSKO-CENTRO",
            nombre="Kiosco Centro",
            sucursal=cls.sucursal_centro,
        )
        cls.kiosko_centro.set_clave("secreto123")
        cls.kiosko_centro.save()

        cls.kiosko_norte = TabletKiosko.objects.create(
            codigo="KIOSKO-NORTE",
            nombre="Kiosco Norte",
            sucursal=cls.sucursal_norte,
        )
        cls.kiosko_norte.set_clave("secreto456")
        cls.kiosko_norte.save()

    def _request(self, user):
        request = RequestFactory().get("/admin/")
        request.user = user
        return request

    # --- what must be registered -------------------------------------------

    def test_operational_models_are_registered(self):
        from clinical.models import FichaClinicaDocumento
        from customers.models import (
            ProspectoConversionBorrador,
            ProspectoConversionBorradorDocumento,
        )
        from billing.models import PagoCita
        from operations.models import (
            CitaEspecialista,
            CitaProspecto,
            EventoConfirmacionCita,
        )

        for model in (
            Sucursal,
            TabletKiosko,
            AgendaHabitualEspecialista,
            Ticket,
            Notification,
            NotificationReadAudit,
            FichaClinicaDocumento,
            ProspectoConversionBorrador,
            ProspectoConversionBorradorDocumento,
            PagoCita,
            CitaMaquinaria,
            CitaEspecialista,
            CitaProspecto,
            EventoConfirmacionCita,
            BranchAdminAuditLog,
            BackupAuditLog,
        ):
            with self.subTest(model=model.__name__):
                self.assertIn(model, admin.site._registry)

    # --- what must NEVER be registered -------------------------------------

    def test_credential_models_are_never_registered(self):
        """AgentToken decrypts to the raw bearer; EnlaceVerificacionCita.token
        is the biometric magic link. Neither may reach the admin."""
        for model in (AgentToken, EnlaceVerificacionCita):
            with self.subTest(model=model.__name__):
                self.assertNotIn(model, admin.site._registry)

    # --- branch scope ------------------------------------------------------

    def test_branch_admin_only_sees_own_branch_rows(self):
        request = self._request(self.admin_centro)

        qs = admin.site._registry[Sucursal].get_queryset(request)
        self.assertEqual(list(qs), [self.sucursal_centro])

        qs = admin.site._registry[TabletKiosko].get_queryset(request)
        self.assertEqual(list(qs), [self.kiosko_centro])

    def test_admin_general_sees_every_branch(self):
        request = self._request(self.admin_general)

        qs = admin.site._registry[Sucursal].get_queryset(request)
        self.assertIn(self.sucursal_centro, qs)
        self.assertIn(self.sucursal_norte, qs)

        qs = admin.site._registry[TabletKiosko].get_queryset(request)
        self.assertEqual(set(qs), {self.kiosko_centro, self.kiosko_norte})

    # --- append-only trails ------------------------------------------------

    def test_audit_trails_are_read_only(self):
        request = self._request(self.admin_general)
        for model in (
            BackupAuditLog,
            BranchAdminAuditLog,
            NotificationReadAudit,
            Notification,
        ):
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))

    # --- secrets in forms --------------------------------------------------

    def test_kiosk_form_never_shows_the_stored_hash(self):
        request = self._request(self.admin_general)
        model_admin = admin.site._registry[TabletKiosko]
        form_class = model_admin.get_form(request)
        form = form_class()

        self.assertNotIn("clave", form.fields)
        self.assertIn("clave_nueva", form.fields)

    def test_kiosk_form_requires_a_key_on_create(self):
        request = self._request(self.admin_general)
        model_admin = admin.site._registry[TabletKiosko]
        form_class = model_admin.get_form(request)

        form = form_class(
            data={
                "codigo": "KIOSKO-NUEVO",
                "nombre": "Kiosco Nuevo",
                "sucursal": self.sucursal_centro.pk,
                "activo": "on",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("clave_nueva", form.errors)

    def test_kiosk_new_key_is_hashed_on_save(self):
        request = self._request(self.admin_general)
        model_admin = admin.site._registry[TabletKiosko]
        form_class = model_admin.get_form(request)
        form = form_class(
            data={
                "codigo": "KIOSKO-NUEVO",
                "nombre": "Kiosco Nuevo",
                "sucursal": self.sucursal_centro.pk,
                "activo": "on",
                "clave_nueva": "clave-en-plano",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save(commit=False)
        model_admin.save_model(request, obj, form, change=False)
        obj.save()

        self.assertNotEqual(obj.clave, "clave-en-plano")
        self.assertTrue(obj.check_clave("clave-en-plano"))
