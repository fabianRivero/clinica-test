"""Django admin coverage for the Maquinaria catalog.

`Maquinaria` is managed from the app catalog (`/cms/catalogos/maquinaria`)
and, since `feat(catalogs): la maquinaria tambien se gestiona desde el
django admin`, from the Django admin too. This file lives under the
`test_*.py` name so pytest collects it: the sibling `catalogs/tests.py`
does NOT match pytest's default `python_files` pattern, so tests placed
there never run in the full suite.
"""

from django.conf import settings
from django.contrib import admin
from django.test import Client, TestCase, override_settings

from accounts.models import Rol, Usuario
from catalogs.models import Maquinaria, Sucursal


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
)
class MaquinariaDjangoAdminTests(TestCase):
    """Maquinaria must also be manageable from the Django admin.

    The app catalog is the primary UI; the Django admin is the back-office
    escape hatch for the same table.

    The branch picker must expose branch NAMES (not raw ids), the same
    contract the app catalog honours after `sucursalId` became a `select`.

    The staticfiles backend override is test-only: production serves hashed
    static files from a built manifest (whitenoise
    `CompressedManifestStaticFilesStorage`), which does not exist in the test
    environment and would turn every admin page render into a 500.
    """

    @classmethod
    def setUpTestData(cls):
        admin_role = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        cls.admin = Usuario.objects.create_superuser(
            username="maq_admin",
            password="test",
            primer_nombre="Maq",
            apellido_paterno="Admin",
            rol=admin_role,
        )
        cls.sucursal_centro = Sucursal.objects.create(
            nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True
        )
        cls.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )
        cls.laser = Maquinaria.objects.create(
            nombre="Laser diodo",
            marca="Alma",
            cantidad_total=2,
            sucursal=cls.sucursal_centro,
        )
        cls.camilla_global = Maquinaria.objects.create(
            nombre="Camilla", cantidad_total=1, sucursal=None
        )

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.admin)

    def test_maquinaria_is_registered_in_the_django_admin(self):
        self.assertIn(Maquinaria, admin.site._registry)

    def test_admin_changelist_shows_the_maquinaria_rows(self):
        response = self.client.get("/admin/catalogs/maquinaria/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Laser diodo")
        self.assertContains(response, "Camilla")

    def test_admin_form_offers_branch_names_not_raw_ids(self):
        response = self.client.get("/admin/catalogs/maquinaria/add/")
        self.assertEqual(response.status_code, 200)

        # ``field.choices`` is exactly what the rendered <select> contains:
        # (value, label) pairs, where the label comes from Sucursal.__str__
        # (the branch name). The empty choice is the "global resource" one.
        field = response.context["adminform"].form.fields["sucursal"]
        options = [(str(label), value) for value, label in field.choices if value != ""]

        self.assertIn(("Centro", self.sucursal_centro.pk), options)
        self.assertIn(("Norte", self.sucursal_norte.pk), options)
        # The label a user reads is the branch name, never the numeric id.
        for label, value in options:
            self.assertNotEqual(label, str(value))

        # And the names really reach the HTML the admin renders.
        self.assertContains(response, "Centro")
        self.assertContains(response, "Norte")

    def test_admin_form_allows_a_global_row_with_no_branch(self):
        """A null branch means "global resource" (admin principal only)."""
        response = self.client.get("/admin/catalogs/maquinaria/add/")
        self.assertEqual(response.status_code, 200)
        field = response.context["adminform"].form.fields["sucursal"]
        self.assertFalse(field.required)

    def test_admin_can_assign_a_branch_to_a_row(self):
        response = self.client.post(
            "/admin/catalogs/maquinaria/add/",
            {
                "nombre": "Ultrasonido",
                "marca": "BTL",
                "descripcion": "",
                "cantidad_total": 1,
                "sucursal": str(self.sucursal_norte.pk),
                "activo": "on",
                "_save": "Guardar",
            },
        )
        self.assertEqual(response.status_code, 302, response.content)
        row = Maquinaria.objects.get(nombre="Ultrasonido")
        self.assertEqual(row.sucursal_id, self.sucursal_norte.pk)
