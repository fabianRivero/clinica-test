"""API integration tests for the `maquinaria` admin catalog.

Covers:
- List endpoint (admin principal sees all; admin_sucursal sees globales + own)
- Dedicated create endpoint (admin_principal global OK; admin_sucursal global 403)
- Dedicated update endpoint (admin_sucursal cannot edit globales or other branch)
- Permission predicates for both endpoints.

Part of the appointment-reservation-redesign change.
"""

import json

from django.test import TestCase

from accounts.models import Rol, Usuario
from catalogs.models import Maquinaria, Sucursal


class MaquinariaCatalogApiTests(TestCase):
    def setUp(self):
        self.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")

        self.sucursal_centro = Sucursal.objects.create(
            nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True,
            es_principal=True,
        )
        self.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )

        self.admin_general = Usuario.objects.create_user(
            username="admin.general.maq",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="General",
            rol=self.rol_admin_principal,
            sucursal=self.sucursal_centro,
        )
        self.admin_centro = Usuario.objects.create_user(
            username="admin.centro.maq",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Centro",
            rol=self.rol_admin_sucursal,
            sucursal=self.sucursal_centro,
        )
        self.admin_norte = Usuario.objects.create_user(
            username="admin.norte.maq",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Norte",
            rol=self.rol_admin_sucursal,
            sucursal=self.sucursal_norte,
        )

    def _create(self, **overrides):
        payload = {
            "nombre": "Laser diodo",
            "marca": "Alma",
            "descripcion": "Laser para depilacion.",
            "cantidadTotal": 2,
            "sucursalId": None,
            "activo": True,
        }
        payload.update(overrides)
        return json.dumps(payload).encode("utf-8")

    def test_admin_general_sees_globales_plus_own(self):
        """admin_principal sees globales + own branch only (active-branch scope)."""
        Maquinaria.objects.create(nombre="Global", cantidad_total=1, sucursal=None)
        Maquinaria.objects.create(
            nombre="Centro Laser", cantidad_total=1, sucursal=self.sucursal_centro
        )
        Maquinaria.objects.create(
            nombre="Norte Laser", cantidad_total=1, sucursal=self.sucursal_norte
        )

        self.client.force_login(self.admin_general)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        self.assertEqual(response.status_code, 200)
        nombres = {item["title"] for item in response.json()["items"]}
        # admin_general is assigned to sucursal_centro, so they see
        # Global + Centro Laser, but NOT Norte Laser.
        self.assertSetEqual(nombres, {"Global", "Centro Laser"})

    def test_admin_sucursal_sees_globales_plus_own(self):
        """admin_sucursal sees globales + own; not other branches."""
        Maquinaria.objects.create(nombre="Global", cantidad_total=1, sucursal=None)
        Maquinaria.objects.create(
            nombre="Centro Laser", cantidad_total=1, sucursal=self.sucursal_centro
        )
        Maquinaria.objects.create(
            nombre="Norte Laser", cantidad_total=1, sucursal=self.sucursal_norte
        )

        self.client.force_login(self.admin_centro)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        self.assertEqual(response.status_code, 200)
        nombres = {item["title"] for item in response.json()["items"]}
        self.assertSetEqual(nombres, {"Global", "Centro Laser"})

    def test_admin_principal_creates_global_maquinaria(self):
        """admin_principal can create a global (sucursal=null) row."""
        self.client.force_login(self.admin_general)
        response = self.client.post(
            "/api/admin/catalogos/maquinaria/crear/",
            data=self._create(nombre="Camilla global", sucursalId=None),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        row = Maquinaria.objects.get(nombre="Camilla global")
        self.assertIsNone(row.sucursal_id)
        self.assertEqual(row.cantidad_total, 2)

    def test_admin_sucursal_cannot_create_global_maquinaria(self):
        """admin_sucursal attempting sucursalId=null is rejected."""
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            "/api/admin/catalogos/maquinaria/crear/",
            data=self._create(nombre="Hacked global", sucursalId=None),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("sucursalId", response.json()["errors"])
        self.assertFalse(Maquinaria.objects.filter(nombre="Hacked global").exists())

    def test_admin_sucursal_cannot_assign_other_branch(self):
        """admin_sucursal attempting to assign to a different branch is rejected."""
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            "/api/admin/catalogos/maquinaria/crear/",
            data=self._create(nombre="Hacked cross", sucursalId=self.sucursal_norte.pk),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("sucursalId", response.json()["errors"])
        self.assertFalse(Maquinaria.objects.filter(nombre="Hacked cross").exists())

    def test_admin_sucursal_creates_own_branch_maquinaria(self):
        """admin_sucursal creating for own branch succeeds."""
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            "/api/admin/catalogos/maquinaria/crear/",
            data=self._create(nombre="Mio", sucursalId=self.sucursal_centro.pk),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        row = Maquinaria.objects.get(nombre="Mio")
        self.assertEqual(row.sucursal_id, self.sucursal_centro.pk)

    def test_admin_sucursal_cannot_edit_global(self):
        """admin_sucursal attempting to PATCH a global row is 403."""
        global_row = Maquinaria.objects.create(
            nombre="Global", cantidad_total=1, sucursal=None
        )
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            f"/api/admin/catalogos/maquinaria/{global_row.pk}/actualizar/",
            data=self._create(nombre="Global edited", sucursalId=None),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)

    def test_admin_sucursal_cannot_edit_other_branch(self):
        """admin_sucursal attempting to PATCH a row in another branch is 403."""
        other = Maquinaria.objects.create(
            nombre="Norte Laser", cantidad_total=1, sucursal=self.sucursal_norte
        )
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            f"/api/admin/catalogos/maquinaria/{other.pk}/actualizar/",
            data=self._create(nombre="Norte hacked", sucursalId=self.sucursal_norte.pk),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)

    def test_admin_sucursal_edits_own_branch(self):
        """admin_sucursal can PATCH a row in their own branch."""
        own = Maquinaria.objects.create(
            nombre="Mio", cantidad_total=1, sucursal=self.sucursal_centro
        )
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            f"/api/admin/catalogos/maquinaria/{own.pk}/actualizar/",
            data=self._create(
                nombre="Mio actualizado", cantidadTotal=5, sucursalId=self.sucursal_centro.pk
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        own.refresh_from_db()
        self.assertEqual(own.nombre, "Mio actualizado")
        self.assertEqual(own.cantidad_total, 5)

    def _sucursal_field(self, response):
        """Return the `sucursalId` field definition of the catalog payload."""
        fields = {field["name"]: field for field in response.json()["fields"]}
        self.assertIn("sucursalId", fields)
        return fields["sucursalId"]

    def test_sucursal_field_is_a_select_that_lists_branch_names(self):
        """The sucursal input must offer branch NAMES, not raw ids."""
        self.client.force_login(self.admin_general)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        self.assertEqual(response.status_code, 200, response.content)

        field = self._sucursal_field(response)
        self.assertEqual(field["inputType"], "select")
        self.assertEqual(field["valueType"], "number")
        # admin_principal may leave it empty for a global row.
        self.assertTrue(field["allowEmpty"])

        options = field["options"]
        by_label = {option["label"]: option for option in options}
        self.assertIn("Centro", by_label)
        self.assertIn("Norte", by_label)
        self.assertEqual(by_label["Centro"]["value"], self.sucursal_centro.pk)
        self.assertEqual(by_label["Norte"]["value"], self.sucursal_norte.pk)

    def test_admin_principal_sees_every_branch_in_the_sucursal_options(self):
        """admin_principal may assign any branch, so all of them are offered."""
        self.client.force_login(self.admin_general)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        field = self._sucursal_field(response)
        labels = [option["label"] for option in field["options"]]
        self.assertIn("Centro", labels)
        self.assertIn("Norte", labels)
        # Every option must be a branch that actually exists.
        self.assertTrue(
            set(labels).issubset(
                set(Sucursal.objects.values_list("nombre", flat=True))
            )
        )

    def test_admin_sucursal_only_sees_its_own_branch_in_the_options(self):
        """admin_sucursal can neither reach another branch nor create globals.

        Offering those choices would only produce a 400 on submit, so the
        picker must expose exactly what the backend accepts for this role.
        """
        self.client.force_login(self.admin_centro)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        field = self._sucursal_field(response)
        self.assertEqual(
            [option["label"] for option in field["options"]],
            ["Centro"],
        )
        self.assertFalse(field["allowEmpty"])

    def test_deactivated_branch_stays_listed_and_marked(self):
        """A deactivated branch keeps its option (marked) so editing a row
        assigned to it cannot silently clear the assignment."""
        self.sucursal_norte.activa = False
        self.sucursal_norte.save(update_fields=["activa"])

        self.client.force_login(self.admin_general)
        response = self.client.get("/api/admin/catalogos/maquinaria/")
        field = self._sucursal_field(response)
        options = {option["label"]: option for option in field["options"]}
        self.assertIn("Norte", options)
        self.assertEqual(options["Norte"]["value"], self.sucursal_norte.pk)
        self.assertEqual(options["Norte"].get("secondaryLabel"), "Inactiva")

    def test_creation_validates_cantidad_min(self):
        """cantidadTotal=0 is rejected."""
        self.client.force_login(self.admin_general)
        response = self.client.post(
            "/api/admin/catalogos/maquinaria/crear/",
            data=self._create(nombre="Sin cantidad", cantidadTotal=0, sucursalId=self.sucursal_centro.pk),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("cantidadTotal", response.json()["errors"])


class MaquinariaCatalogFilterTests(TestCase):
    """The catalog toolbar must work for maquinaria.

    The page renders a "Buscar por titulo..." box and a "Filtrar por estado"
    select; the frontend turns them into `?q=` and `?active=` on
    `/api/admin/catalogos/maquinaria/`. Every other catalog honours both
    params, maquinaria used to ignore them and always returned the full list.
    """

    @classmethod
    def setUpTestData(cls):
        cls.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        cls.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")

        cls.sucursal_centro = Sucursal.objects.create(
            nombre="Centro",
            ciudad="La Paz",
            direccion="Av. 1",
            activa=True,
            es_principal=True,
        )
        cls.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )

        cls.admin_general = Usuario.objects.create_user(
            username="admin.general.filtros",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="General",
            rol=cls.rol_admin_principal,
            sucursal=cls.sucursal_centro,
        )
        cls.admin_centro = Usuario.objects.create_user(
            username="admin.centro.filtros",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Centro",
            rol=cls.rol_admin_sucursal,
            sucursal=cls.sucursal_centro,
        )

        # Visible to everyone in scope (global rows).
        cls.laser = Maquinaria.objects.create(
            nombre="Laser diodo", cantidad_total=1, sucursal=None, activo=True
        )
        cls.camilla_inactiva = Maquinaria.objects.create(
            nombre="Camilla vieja", cantidad_total=1, sucursal=None, activo=False
        )
        # Owned by the admin's own branch.
        cls.equipo_activo = Maquinaria.objects.create(
            nombre="Equipo de ultrasonido",
            cantidad_total=1,
            sucursal=cls.sucursal_centro,
            activo=True,
        )
        # Another branch: must stay invisible even with a filter.
        cls.equipo_ajeno = Maquinaria.objects.create(
            nombre="Equipo del norte",
            cantidad_total=1,
            sucursal=cls.sucursal_norte,
            activo=True,
        )

    def setUp(self):
        self.url = "/api/admin/catalogos/maquinaria/"

    def _titles(self, **params):
        self.client.force_login(self.admin_general)
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return [item["title"] for item in response.json()["items"]]

    def test_search_by_title_filters_the_items(self):
        self.assertEqual(self._titles(q="laser"), ["Laser diodo"])

    def test_search_by_title_is_case_insensitive(self):
        self.assertEqual(self._titles(q="LASER"), ["Laser diodo"])

    def test_search_by_title_matches_a_partial_title(self):
        self.assertEqual(self._titles(q="camilla"), ["Camilla vieja"])

    def test_search_that_matches_nothing_returns_no_items(self):
        self.assertEqual(self._titles(q="zzz_no_existe"), [])

    def test_active_filter_true_returns_only_active_items(self):
        titles = self._titles(active="true")
        self.assertIn("Laser diodo", titles)
        self.assertNotIn("Camilla vieja", titles)

    def test_active_filter_false_returns_only_inactive_items(self):
        titles = self._titles(active="false")
        self.assertEqual(titles, ["Camilla vieja"])

    def test_active_filter_all_returns_every_visible_item(self):
        titles = self._titles(active="all")
        self.assertIn("Laser diodo", titles)
        self.assertIn("Camilla vieja", titles)
        self.assertIn("Equipo de ultrasonido", titles)

    def test_search_and_active_filter_combine(self):
        self.assertEqual(self._titles(q="camilla", active="false"), ["Camilla vieja"])
        self.assertEqual(self._titles(q="camilla", active="true"), [])

    def test_filters_do_not_break_branch_visibility(self):
        """A filter must never widen what the role is allowed to see."""
        self.client.force_login(self.admin_centro)
        response = self.client.get(self.url, {"active": "true"})
        titles = [item["title"] for item in response.json()["items"]]
        self.assertIn("Equipo de ultrasonido", titles)
        self.assertNotIn("Equipo del norte", titles)


class MaquinariaBranchScopeTests(TestCase):
    """Branch admins manage ONLY their own branch's machinery.

    Rules (admin_sucursal):
    - The management surface (`?scope=administrables`) lists only the rows
      of their own branch: no global rows, no rows of another branch.
    - The operational list (no scope) keeps the global rows, because the
      reservation/conflict engine treats a global machine as usable by any
      branch (`operations/scheduling.py`).
    - Only the admin principal may deactivate (soft delete) machinery.
    """

    @classmethod
    def setUpTestData(cls):
        cls.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        cls.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")

        cls.sucursal_centro = Sucursal.objects.create(
            nombre="Centro",
            ciudad="La Paz",
            direccion="Av. 1",
            activa=True,
            es_principal=True,
        )
        cls.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )

        cls.admin_general = Usuario.objects.create_user(
            username="admin.general.scope",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="General",
            rol=cls.rol_admin_principal,
            sucursal=cls.sucursal_centro,
        )
        cls.admin_centro = Usuario.objects.create_user(
            username="admin.centro.scope",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Centro",
            rol=cls.rol_admin_sucursal,
            sucursal=cls.sucursal_centro,
        )

        cls.global_maq = Maquinaria.objects.create(
            nombre="Bano de parafina", cantidad_total=1, sucursal=None
        )
        cls.centro_maq = Maquinaria.objects.create(
            nombre="Camilla electrica",
            cantidad_total=1,
            sucursal=cls.sucursal_centro,
        )
        cls.norte_maq = Maquinaria.objects.create(
            nombre="Criolipolisis", cantidad_total=1, sucursal=cls.sucursal_norte
        )

    def setUp(self):
        self.url = "/api/admin/catalogos/maquinaria/"
        self.estado_url = "/api/admin/catalogos/maquinaria/{pk}/estado/"

    def _titles(self, user, **params):
        self.client.force_login(user)
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return [item["title"] for item in response.json()["items"]]

    def test_management_scope_shows_only_own_branch_to_a_branch_admin(self):
        titles = self._titles(self.admin_centro, scope="administrables")
        self.assertEqual(titles, ["Camilla electrica"])

    def test_management_scope_never_leaks_another_branch(self):
        for scope in ({}, {"scope": "administrables"}):
            with self.subTest(scope=scope):
                titles = self._titles(self.admin_centro, **scope)
                self.assertNotIn("Criolipolisis", titles)

    def test_operational_list_keeps_global_rows_for_a_branch_admin(self):
        """The reservation flow needs the global machinery to stay listable."""
        titles = self._titles(self.admin_centro)
        self.assertIn("Bano de parafina", titles)
        self.assertIn("Camilla electrica", titles)
        self.assertNotIn("Criolipolisis", titles)

    def test_management_scope_keeps_global_rows_for_the_admin_principal(self):
        titles = self._titles(self.admin_general, scope="administrables")
        self.assertIn("Bano de parafina", titles)
        self.assertIn("Camilla electrica", titles)

    def test_detail_reports_whether_the_user_can_toggle_state(self):
        self.client.force_login(self.admin_centro)
        response = self.client.get(self.url, {"scope": "administrables"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIs(response.json()["canToggleState"], False)

        self.client.force_login(self.admin_general)
        response = self.client.get(self.url, {"scope": "administrables"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIs(response.json()["canToggleState"], True)

    def test_branch_admin_cannot_deactivate_even_own_branch_maquinaria(self):
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            self.estado_url.format(pk=self.centro_maq.pk),
            data=json.dumps({"active": False}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.centro_maq.refresh_from_db()
        self.assertTrue(self.centro_maq.activo)

    def test_branch_admin_cannot_deactivate_another_branch_maquinaria(self):
        self.client.force_login(self.admin_centro)
        response = self.client.post(
            self.estado_url.format(pk=self.norte_maq.pk),
            data=json.dumps({"active": False}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.norte_maq.refresh_from_db()
        self.assertTrue(self.norte_maq.activo)

    def test_admin_principal_can_deactivate(self):
        self.client.force_login(self.admin_general)
        response = self.client.post(
            self.estado_url.format(pk=self.centro_maq.pk),
            data=json.dumps({"active": False}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.centro_maq.refresh_from_db()
        self.assertFalse(self.centro_maq.activo)


class MaquinariaActiveBranchTests(TestCase):
    """The machinery list must follow the branch selector.

    The admin general switches branches with the header selector; the
    machinery catalog has to show the machinery of the branch they are
    inspecting, not the one assigned to their account.
    """

    @classmethod
    def setUpTestData(cls):
        cls.rol_admin_principal = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        cls.rol_admin_sucursal = Rol.objects.create(rol="ADMIN_SUCURSAL")

        cls.sucursal_centro = Sucursal.objects.create(
            nombre="Centro",
            ciudad="La Paz",
            direccion="Av. 1",
            activa=True,
            es_principal=True,
        )
        cls.sucursal_norte = Sucursal.objects.create(
            nombre="Norte", ciudad="Cochabamba", direccion="Av. 2", activa=True
        )

        # The admin general is assigned to Centro, but can inspect any branch.
        cls.admin_general = Usuario.objects.create_user(
            username="admin.general.bucle",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="General",
            rol=cls.rol_admin_principal,
            sucursal=cls.sucursal_centro,
        )
        cls.admin_centro = Usuario.objects.create_user(
            username="admin.centro.bucle",
            password="password123",
            primer_nombre="Admin",
            apellido_paterno="Centro",
            rol=cls.rol_admin_sucursal,
            sucursal=cls.sucursal_centro,
        )

        cls.global_maq = Maquinaria.objects.create(
            nombre="Bano de parafina", cantidad_total=1, sucursal=None
        )
        cls.centro_maq = Maquinaria.objects.create(
            nombre="Camilla electrica", cantidad_total=1, sucursal=cls.sucursal_centro
        )
        cls.norte_maq = Maquinaria.objects.create(
            nombre="Criolipolisis", cantidad_total=1, sucursal=cls.sucursal_norte
        )

    def setUp(self):
        self.url = "/api/admin/catalogos/maquinaria/"

    def _titles(self, user, *, header_branch=None, session_branch=None, **params):
        self.client.force_login(user)
        if session_branch is not None:
            session = self.client.session
            session["selected_branch_id"] = session_branch.pk
            session.save()
        extra = {}
        if header_branch is not None:
            extra["HTTP_X_SELECTED_BRANCH_ID"] = str(header_branch.pk)
        response = self.client.get(self.url, params, **extra)
        self.assertEqual(response.status_code, 200, response.content)
        return [item["title"] for item in response.json()["items"]]

    def test_admin_principal_follows_the_branch_from_the_header(self):
        titles = self._titles(
            self.admin_general, header_branch=self.sucursal_norte
        )
        self.assertIn("Criolipolisis", titles)
        self.assertNotIn("Camilla electrica", titles)

    def test_admin_principal_follows_the_branch_from_the_session(self):
        titles = self._titles(
            self.admin_general, session_branch=self.sucursal_norte
        )
        self.assertIn("Criolipolisis", titles)
        self.assertNotIn("Camilla electrica", titles)

    def test_admin_principal_default_is_its_own_branch(self):
        titles = self._titles(self.admin_general)
        self.assertIn("Camilla electrica", titles)
        self.assertNotIn("Criolipolisis", titles)

    def test_management_scope_follows_the_selected_branch(self):
        titles = self._titles(
            self.admin_general,
            header_branch=self.sucursal_norte,
            scope="administrables",
        )
        self.assertIn("Criolipolisis", titles)
        self.assertNotIn("Camilla electrica", titles)

    def test_branch_admin_ignores_the_selected_branch(self):
        """A branch admin is locked to their own branch, whatever they ask for."""
        titles = self._titles(
            self.admin_centro, header_branch=self.sucursal_norte
        )
        self.assertIn("Camilla electrica", titles)
        self.assertNotIn("Criolipolisis", titles)

    def test_picker_still_offers_every_branch_to_the_admin_principal(self):
        """The picker is not narrowed by the active branch.

        The principal can still assign a row to another branch; that row
        shows up in the list when that branch is the one being inspected.
        """
        self.client.force_login(self.admin_general)
        response = self.client.get(
            self.url,
            {"scope": "administrables"},
            HTTP_X_SELECTED_BRANCH_ID=str(self.sucursal_norte.pk),
        )
        self.assertEqual(response.status_code, 200, response.content)
        field = {f["name"]: f for f in response.json()["fields"]}["sucursalId"]
        labels = [option["label"] for option in field["options"]]
        self.assertIn("Centro", labels)
        self.assertIn("Norte", labels)


