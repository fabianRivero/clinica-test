import json
from datetime import date

from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from accounts.models import Usuario, Rol
from catalogs.models import (
    ProcEstetico,
    ProcEsteticosTipo,
    ServicioConfig,
    Sucursal,
    TipoServicio,
)
from customers.models import Prospecto, Cliente, ProspectoConversionBorrador
import json
from decimal import Decimal

class BranchIsolationTest(TestCase):
    def setUp(self):
        # 1. Crear Roles y Sucursales
        self.rol_admin_gral = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_admin_suc = Rol.objects.create(rol="ADMIN_SUCURSAL")
        
        self.sucursal_norte = Sucursal.objects.create(nombre="Norte", activa=True)
        self.sucursal_sur = Sucursal.objects.create(nombre="Sur", activa=True)

        # 2. Crear Usuarios Administradores
        self.admin_gral = Usuario.objects.create_user(
            username="admin.gral", password="password123", 
            rol=self.rol_admin_gral, sucursal=self.sucursal_norte,
            primer_nombre="Admin", apellido_paterno="Gral"
        )
        
        self.admin_sucursal = Usuario.objects.create_user(
            username="admin.sucursal", password="password123", 
            rol=self.rol_admin_suc, sucursal=self.sucursal_sur,
            primer_nombre="Admin", apellido_paterno="Sur"
        )

        # 3. Configurar Clientes de API
        self.client_gral = Client()
        self.client_gral.login(username="admin.gral", password="password123")
        
        self.client_suc = Client()
        self.client_suc.login(username="admin.sucursal", password="password123")

        # Catalogo necesario para el paso 2 del wizard de conversion.
        self.tipo_serv = TipoServicio.objects.create(tipo="Tratamiento", activo=True)
        self.tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser", activo=True)
        self.proc = ProcEstetico.objects.create(
            proceso="Depilacion", tipo_p_estetico=self.tipo_proc, activo=True
        )
        self.serv_config = ServicioConfig.objects.create(
            tipo_servicio=self.tipo_serv,
            proc_estetico=self.proc,
            precio_base=Decimal("100.00"),
            activo=True,
        )

    def _borrador(self, prospecto, admin):
        """Crea el borrador de conversion con el paso 1 ya completado.

        El flujo de conversion paso a paso vive bajo
        ``/api/admin/prospectos/<id>/conversion/paso-N/``; el paso 2 exige
        que el paso 1 este completo.
        """
        return ProspectoConversionBorrador.objects.create(
            prospecto=prospecto,
            iniciado_por=admin,
            paso_usuario_completado=True,
            datos_usuario={
                "primerNombre": "Test",
                "apellidoPaterno": "Validacion",
                "username": "test.validacion",
                "passwordHash": "x",
                "fechaNacimiento": "1990-01-01",
                "ci": "12345",
            },
        )

    def test_branch_admin_isolation_prospects(self):
        """Un admin de sucursal solo debe ver prospectos de su sucursal."""
        # Crear un prospecto en Norte y otro en Sur
        Prospecto.objects.create(primer_nombre="Ana", segundo_nombre="Norte", apellido_paterno="Test", sucursal_registro=self.sucursal_norte)
        Prospecto.objects.create(primer_nombre="Ana", segundo_nombre="Sur", apellido_paterno="Test", sucursal_registro=self.sucursal_sur)

        # El admin de sucursal (Sur) pide la lista
        response = self.client_suc.get('/api/admin/prospectos/')
        data = response.json()
        
        # Debe ver solo 1 prospecto (el de Sur)
        self.assertEqual(len(data['prospects']), 1)
        # ``segundoNombre`` se expone tal cual viene del prospecto (no
        # concatena el primer nombre).
        self.assertEqual(data['prospects'][0]['segundoNombre'], "Sur")
        self.assertEqual(data['prospects'][0]['primerNombre'], "Ana")

    def test_mandatory_fields_step_2(self):
        """Validar que el Paso 2 falle si faltan campos obligatorios.

        El paso 2 vive hoy en
        ``POST /api/admin/prospectos/<id>/conversion/paso-2/`` (el flujo
        viejo ``/convertir/operacion/`` ya no existe).
        """
        prospecto = Prospecto.objects.create(primer_nombre="Test", apellido_paterno="Validacion", sucursal_registro=self.sucursal_sur)
        self._borrador(prospecto, self.admin_sucursal)

        payload = {
            "serviceConfigId": self.serv_config.id,
            "precioTotal": "850.00",
            "cuotasTotales": 1,
            "sesionesTotales": 1,
            "fechaInicio": str(timezone.localdate()),
            "zonaGeneral": "", # VACIO
            "zonaEspecifica": "Piernas"
        }
        
        response = self.client_suc.post(
            f'/api/admin/prospectos/{prospecto.id}/conversion/paso-2/',
            data=json.dumps(payload),
            content_type='application/json'
        )
        
        # Debe devolver 400 Bad Request
        self.assertEqual(response.status_code, 400)
        self.assertIn("zonaGeneral", response.json().get('errors', {}))

    def test_main_admin_seees_the_selected_branch(self):
        """El admin general ve los prospectos de la sucursal seleccionada.

        El listado esta scopeado por sucursal para TODOS los admins
        (principal incluido): el principal elige la sede con el header
        ``X-Selected-Branch-Id``. Antes el principal veia todas las
        sucursales a la vez; ese contrato ya no existe.
        """
        Prospecto.objects.create(primer_nombre="Ana", segundo_nombre="Norte", apellido_paterno="Test", sucursal_registro=self.sucursal_norte)
        Prospecto.objects.create(primer_nombre="Ana", segundo_nombre="Sur", apellido_paterno="Test", sucursal_registro=self.sucursal_sur)

        # Sin header explicito el principal cae en la sucursal principal
        # (que en este test no existe) -> no ve prospectos.
        sin_header = self.client_gral.get('/api/admin/prospectos/')
        self.assertEqual(sin_header.status_code, 200)
        self.assertEqual(len(sin_header.json()['prospects']), 0)

        # Con el header ve los de la sucursal elegida.
        response = self.client_gral.get(
            '/api/admin/prospectos/',
            HTTP_X_SELECTED_BRANCH_ID=str(self.sucursal_sur.id),
        )
        data = response.json()
        self.assertEqual(len(data['prospects']), 1)
        self.assertEqual(data['prospects'][0]['segundoNombre'], "Sur")

        # Y al cambiar de sucursal ve la otra.
        response = self.client_gral.get(
            '/api/admin/prospectos/',
            HTTP_X_SELECTED_BRANCH_ID=str(self.sucursal_norte.id),
        )
        data = response.json()
        self.assertEqual(len(data['prospects']), 1)
        self.assertEqual(data['prospects'][0]['segundoNombre'], "Norte")
