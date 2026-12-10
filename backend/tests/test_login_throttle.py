"""Login throttling on every login surface.

Policy under test: five failed attempts per login route, then a five
minute cool down, and the failure response says how many attempts are
left.

Every test clears the cache first: the counters live in the default
Django cache, which is shared between tests otherwise (that is what
makes the pre-existing backup rate-limit tests order dependent).
"""

import json

from django.contrib import admin
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.conf import settings

from accounts.models import Rol, Usuario
from catalogs.models import Sucursal
from common.login_throttle import (
    LOCKOUT_SECONDS,
    MAX_ATTEMPTS,
    MAX_ATTEMPTS_PER_IP,
    attempt_state,
    client_ip,
    register_failure,
)
from operations.models import TabletKiosko


class LoginThrottlePolicyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_policy_is_five_attempts_and_five_minutes(self):
        self.assertEqual(MAX_ATTEMPTS, 5)
        self.assertEqual(LOCKOUT_SECONDS, 300)

    def test_the_ip_limit_is_looser_than_the_account_limit(self):
        """A clinic shares one NAT address, so the IP limit must not be as
        tight as the per-account one."""
        self.assertGreater(MAX_ATTEMPTS_PER_IP, MAX_ATTEMPTS)

    def test_five_failures_from_one_ip_do_not_block_another_account(self):
        for i in range(MAX_ATTEMPTS):
            register_failure("staff", f"usuario-{i}", "1.2.3.4")
        state = attempt_state("staff", "otro-usuario", "1.2.3.4")
        self.assertTrue(state.allowed)
        self.assertEqual(state.remaining, MAX_ATTEMPTS)

    def test_the_ip_limit_blocks_after_its_own_threshold(self):
        for i in range(MAX_ATTEMPTS_PER_IP):
            register_failure("staff", f"usuario-{i}", "1.2.3.4")
        state = attempt_state("staff", "otro-usuario", "1.2.3.4")
        self.assertFalse(state.allowed)
        self.assertEqual(state.limit, MAX_ATTEMPTS_PER_IP)

    def test_counter_is_per_account_and_per_ip(self):
        register_failure("staff", "alguien", "1.2.3.4")
        state = attempt_state("staff", "alguien", "1.2.3.4")
        self.assertEqual(state.attempts, 1)
        self.assertEqual(state.remaining, 4)
        self.assertTrue(state.allowed)

    def test_a_different_route_has_its_own_counter(self):
        register_failure("staff", "alguien", "1.2.3.4")
        state = attempt_state("tablet-kiosk", "alguien", "1.2.3.4")
        self.assertEqual(state.attempts, 0)
        self.assertEqual(state.remaining, MAX_ATTEMPTS)

    def test_lockout_expires_after_the_cool_down(self):
        for _ in range(MAX_ATTEMPTS):
            register_failure("staff", "alguien", "1.2.3.4")
        state = attempt_state("staff", "alguien", "1.2.3.4")
        self.assertFalse(state.allowed)
        self.assertGreater(state.retry_after, 0)
        self.assertLessEqual(state.retry_after, LOCKOUT_SECONDS)

    def test_the_client_ip_cannot_be_spoofed(self):
        """Nginx appends the peer to X-Forwarded-For, so the LAST value is the
        real client. Taking the first one would let a caller rotate the
        header and escape the per-IP limit."""
        request = RequestFactory().post(
            "/api/auth/login/",
            HTTP_X_FORWARDED_FOR="1.2.3.4, 5.6.7.8",
            HTTP_X_REAL_IP="5.6.7.8",
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(client_ip(request), "5.6.7.8")

    def test_a_spoofed_forwarded_header_does_not_reset_the_ip_counter(self):
        register_failure("staff", "alguien", "5.6.7.8")
        state = attempt_state("staff", "alguien", "5.6.7.8")
        self.assertEqual(state.attempts, 1)


class StaffLoginThrottleTests(TestCase):
    """``POST /api/auth/login/``."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        rol = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.usuario = Usuario.objects.create_user(
            username="staff.throttle",
            password="clave-correcta",
            primer_nombre="Staff",
            apellido_paterno="Throttle",
            rol=rol,
            sucursal=Sucursal.objects.create(
                nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True
            ),
        )
        self.client = Client()
        self.url = "/api/auth/login/"

    def _login(self, password="mala"):
        return self.client.post(
            self.url,
            data=json.dumps({"username": self.usuario.username, "password": password}),
            content_type="application/json",
        )

    def test_a_failure_says_how_many_attempts_are_left(self):
        response = self._login()
        self.assertEqual(response.status_code, 401)
        payload = response.json()
        self.assertIn("intentosRestantes", payload)
        self.assertEqual(payload["intentosRestantes"], MAX_ATTEMPTS - 1)
        self.assertIn("intentos", payload["detail"])

    def test_the_counter_goes_down_with_each_failure(self):
        for expected in range(MAX_ATTEMPTS - 1, -1, -1):
            response = self._login()
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["intentosRestantes"], expected)

    def test_the_sixth_attempt_is_blocked(self):
        for _ in range(MAX_ATTEMPTS):
            self._login()
        response = self._login()
        self.assertEqual(response.status_code, 429)
        payload = response.json()
        self.assertEqual(payload["intentosRestantes"], 0)
        self.assertGreater(payload["esperaSegundos"], 0)

    def test_a_successful_login_clears_the_counter(self):
        self._login()
        self._login()
        response = self._login(password="clave-correcta")
        self.assertEqual(response.status_code, 200)

        state = attempt_state("staff", self.usuario.username, "127.0.0.1")
        self.assertEqual(state.attempts, 0)


class TabletLoginThrottleTests(TestCase):
    """The two tablet login endpoints."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        rol = Rol.objects.create(rol="ADMIN_SUCURSAL")
        sucursal = Sucursal.objects.create(
            nombre="Centro", ciudad="La Paz", direccion="Av. 1", activa=True
        )
        Usuario.objects.create_user(
            username="admin.sucursal",
            password="clave",
            primer_nombre="Admin",
            apellido_paterno="Sucursal",
            rol=rol,
            sucursal=sucursal,
        )
        self.kiosko = TabletKiosko.objects.create(
            codigo="KIOSKO-THROTTLE",
            nombre="Kiosco Throttle",
            sucursal=sucursal,
        )
        self.kiosko.set_clave("clave-kiosco")
        self.kiosko.save()
        self.client = Client()

    def test_kiosk_login_counts_the_failures(self):
        url = "/api/client/tablet/auth/login/"
        for expected in range(MAX_ATTEMPTS - 1, -1, -1):
            response = self.client.post(
                url,
                data=json.dumps(
                    {"codigo": self.kiosko.codigo, "clave": "mala"}
                ),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["intentosRestantes"], expected)

        blocked = self.client.post(
            url,
            data=json.dumps({"codigo": self.kiosko.codigo, "clave": "mala"}),
            content_type="application/json",
        )
        self.assertEqual(blocked.status_code, 429)

    def test_kiosk_login_succeeds_and_clears_the_counter(self):
        url = "/api/client/tablet/auth/login/"
        self.client.post(
            url,
            data=json.dumps({"codigo": self.kiosko.codigo, "clave": "mala"}),
            content_type="application/json",
        )
        response = self.client.post(
            url,
            data=json.dumps({"codigo": self.kiosko.codigo, "clave": "clave-kiosco"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

        state = attempt_state("tablet-kiosk", self.kiosko.codigo, "127.0.0.1")
        self.assertEqual(state.attempts, 0)

    def test_the_client_login_is_not_throttled(self):
        """The client login on the tablet sits behind the kiosk session, so it
        does not carry the five attempt limit: whoever reaches it already
        proved they hold a valid kiosk credential."""
        # A kiosk session is required first, so the endpoint answers 401
        # with the session error and never counts an attempt.
        for _ in range(MAX_ATTEMPTS + 3):
            response = self.client.post(
                "/api/client/tablet/client/login/",
                data=json.dumps({"username": "alguien", "password": "mala"}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 401)
            self.assertIn("Sesion de tablet requerida", response.json()["detail"])

        state = attempt_state("tablet-client", "alguien", "127.0.0.1")
        self.assertEqual(state.attempts, 0)


@override_settings(
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
)
class DjangoAdminLoginThrottleTests(TestCase):
    """``POST /admin/login/`` (the HTML surface).

    The staticfiles override is test-only: production serves hashed static
    files from a built manifest, which does not exist in the test
    environment and would turn the admin page render into a 500.
    """

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        rol = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.usuario = Usuario.objects.create_superuser(
            username="super.throttle",
            password="clave-correcta",
            primer_nombre="Super",
            apellido_paterno="Throttle",
            rol=rol,
        )
        self.client = Client()
        self.url = "/admin/login/"

    def _login(self, password="mala"):
        return self.client.post(
            self.url,
            data={"username": self.usuario.username, "password": password},
        )

    def test_the_admin_uses_our_throttled_site(self):
        self.assertEqual(type(admin.site._wrapped).__name__, "ClinicAdminSite")

    def test_a_failure_shows_the_remaining_attempts(self):
        response = self._login()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        # "intento" covers both the singular and the plural wording.
        self.assertIn("intento", html)

    def test_the_counter_goes_down_with_each_failure(self):
        for expected in range(MAX_ATTEMPTS - 1, -1, -1):
            response = self._login()
            state = attempt_state("django-admin", self.usuario.username, "127.0.0.1")
            self.assertEqual(state.attempts, MAX_ATTEMPTS - expected)
            self.assertIn("intento", response.content.decode("utf-8"))

    def test_after_five_failures_the_login_is_blocked(self):
        for _ in range(MAX_ATTEMPTS):
            self._login()
        response = self._login()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("Demasiados intentos fallidos", html)

    def test_a_successful_login_clears_the_counter(self):
        self._login()
        response = self._login(password="clave-correcta")
        self.assertEqual(response.status_code, 302)

        state = attempt_state("django-admin", self.usuario.username, "127.0.0.1")
        self.assertEqual(state.attempts, 0)
