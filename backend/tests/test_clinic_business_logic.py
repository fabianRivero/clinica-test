from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from accounts.models import Usuario, Rol
from catalogs.models import (
    Sucursal, ServicioConfig, ProcEstetico, ProcEsteticosTipo, TipoServicio,
    TipoPiel, GradoDeshidratacion, GrosorPiel
)
from customers.models import Prospecto, Cliente, ProspectoConversionBorrador
from staff.models import Especialista
import json
from decimal import Decimal

class ClinicBusinessTests(TestCase):
    def setUp(self):
        # Configuración de base: Roles
        self.rol_admin_gral = Rol.objects.create(rol="ADMIN_PRINCIPAL")
        self.rol_admin_suc = Rol.objects.create(rol="ADMIN_SUCURSAL")
        self.rol_trabajador = Rol.objects.create(rol="TRABAJADOR")
        
        # Sucursales
        self.suc_norte = Sucursal.objects.create(nombre="Norte", activa=True)
        self.suc_sur = Sucursal.objects.create(nombre="Sur", activa=True)

        # Catálogos básicos para validaciones
        self.tipo_piel = TipoPiel.objects.create(nombre="Seca", activo=True)
        self.grado_desh = GradoDeshidratacion.objects.create(nombre="Leve", activo=True)
        self.grosor_piel = GrosorPiel.objects.create(nombre="Fino", activo=True)
        
        self.tipo_serv = TipoServicio.objects.create(tipo="Tratamiento", activo=True)
        self.tipo_proc = ProcEsteticosTipo.objects.create(tipo="Laser", activo=True)
        self.proc = ProcEstetico.objects.create(
            proceso="Depilacion", tipo_p_estetico=self.tipo_proc, activo=True
        )
        self.serv_config = ServicioConfig.objects.create(
            tipo_servicio=self.tipo_serv, proc_estetico=self.proc, precio_base=Decimal("100.00"), activo=True
        )

        # Usuarios
        self.admin_gral = Usuario.objects.create_user(
            username="admin.gral", password="password123", rol=self.rol_admin_gral, sucursal=self.suc_norte
        )
        self.admin_sur = Usuario.objects.create_user(
            username="admin.sur", password="password123", rol=self.rol_admin_suc, sucursal=self.suc_sur
        )

        self.client_gral = Client()
        self.client_gral.login(username="admin.gral", password="password123")
        
        self.client_sur = Client()
        self.client_sur.login(username="admin.sur", password="password123")

    # --- TESTS DE AISLAMIENTO ---
    
    def _borrador(self, prospecto, admin, *, operacion_completada=False):
        """Borrador de conversion con el paso 1 ya completado.

        El flujo paso a paso vive bajo
        ``/api/admin/prospectos/<id>/conversion/paso-N/``. El paso 2 exige
        el paso 1 completo; el paso 3 exige ademas el paso 2 (``datos_operacion``
        con el ``serviceConfigId``).
        """
        kwargs = {}
        if operacion_completada:
            kwargs = {
                "paso_operacion_completado": True,
                "datos_operacion": {
                    "serviceConfigId": self.serv_config.id,
                    "precioTotal": "500.00",
                    "cuotasTotales": 1,
                    "sesionesTotales": 1,
                    "fechaInicio": str(timezone.localdate()),
                    "zonaGeneral": "Rostro",
                    "zonaEspecifica": "Mejilla",
                },
            }
        return ProspectoConversionBorrador.objects.create(
            prospecto=prospecto,
            iniciado_por=admin,
            paso_usuario_completado=True,
            datos_usuario={
                "primerNombre": "Test",
                "apellidoPaterno": "Valid",
                "username": "test.valid",
                "passwordHash": "x",
                "fechaNacimiento": "1990-01-01",
                "ci": "12345",
            },
            **kwargs,
        )

    def test_prospect_isolation(self):
        """Un admin de sucursal solo debe ver sus prospectos."""
        Prospecto.objects.create(primer_nombre="Norte", apellido_paterno="Test", sucursal_registro=self.suc_norte)
        Prospecto.objects.create(primer_nombre="Sur", apellido_paterno="Test", sucursal_registro=self.suc_sur)

        response = self.client_sur.get('/api/admin/prospectos/')
        self.assertEqual(len(response.json()['prospects']), 1)
        # ``segundoNombre`` se expone tal cual (no concatena el primer
        # nombre): este prospecto no tiene segundo nombre.
        self.assertEqual(response.json()['prospects'][0]['primerNombre'], "Sur")
        self.assertEqual(response.json()['prospects'][0]['segundoNombre'], "")

    # --- TESTS DE CONVERSION (4 PASOS) ---

    def test_step_2_mandatory_zones(self):
        """El paso 2 debe exigir zona general y especifica."""
        prospecto = Prospecto.objects.create(primer_nombre="Test", apellido_paterno="Valid", sucursal_registro=self.suc_sur)
        self._borrador(prospecto, self.admin_sur)
        
        url = f'/api/admin/prospectos/{prospecto.id}/conversion/paso-2/'
        payload = {
            "serviceConfigId": self.serv_config.id,
            "precioTotal": "500.00",
            "cuotasTotales": 1,
            "sesionesTotales": 1,
            "fechaInicio": str(timezone.localdate()),
            "zonaGeneral": "", # VACIO
            "zonaEspecifica": "" # VACIO
        }
        
        response = self.client_sur.post(url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        errors = response.json().get('errors', {})
        self.assertIn("zonaGeneral", errors)
        self.assertIn("zonaEspecifica", errors)

    def test_step_3_mandatory_medical_analysis(self):
        """El paso 3 ya no exige el analisis estetico.

        Los tres catalogos compartidos (tipo de piel, grado de deshidratacion
        y grosor) caen en su valor por defecto, asi que el paso avanza aunque
        la professional no los elija. Si el default no esta en la base, el
        error lo dice explicitamente.
        """
        prospecto = Prospecto.objects.create(primer_nombre="Test", apellido_paterno="Med", sucursal_registro=self.suc_sur)
        self._borrador(prospecto, self.admin_sur, operacion_completada=True)
        # Necesitamos el PDF ficticio para que no falle por falta de archivo (usando mock o simulando multipart)
        from django.core.files.uploadedfile import SimpleUploadedFile
        pdf_file = SimpleUploadedFile("ficha.pdf", b"file_content", content_type="application/pdf")

        url = f'/api/admin/prospectos/{prospecto.id}/conversion/paso-3/'

        # Datos medicos sin analisis estetico
        medical_data = {
            "fechaFicha": str(timezone.localdate()),
            "analisisEstetico": {
                "tipoPielId": "",
                "gradoDeshidratacionId": "",
                "grosorPielId": ""
            }
        }

        response = self.client_sur.post(url, {
            "payload": json.dumps(medical_data),
            "documentoEscaneado": pdf_file
        })

        # Sin los catalogos por defecto en la base, el error es explicito.
        self.assertEqual(response.status_code, 400)
        errors = response.json().get('errors', {})
        self.assertIn("analisisEstetico.tipoPielId", errors)
        self.assertIn("analisisEstetico.grosorPielId", errors)

        # Con los defaults cargados, el paso 3 avanza sin analisis.
        TipoPiel.objects.get_or_create(nombre="Piel normal", defaults={"orden": 1})
        GradoDeshidratacion.objects.get_or_create(nombre="Leve", defaults={"orden": 1})
        GrosorPiel.objects.get_or_create(nombre="Media", defaults={"orden": 1})

        response = self.client_sur.post(url, {
            "payload": json.dumps(medical_data),
            "documentoEscaneado": pdf_file
        })

        self.assertEqual(response.status_code, 200)

    # --- TESTS DE ESPECIALISTAS ---

    def test_specialist_creation_auto_branch(self):
        """Admin de sucursal crea especialista y se le asigna su sucursal automaticamente."""
        url = '/api/admin/equipo/crear/'
        payload = {
            "username": "esp.nuevo",
            "password": "password123",
            "primerNombre": "Juan",
            "apellidoPaterno": "Perez",
            "ci": "123456",
            "telefono": "788888",
            "fechaNacimiento": "1990-01-01",
            "specialtyIds": []
            # NO ENVIAMOS branchId, debe tomar la del admin (Sur)
        }
        
        response = self.client_sur.post(url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 201, response.content)
        
        # Verificar en BD. La sucursal base de un especialista vive en
        # ``Especialista.sucursal_base``; ``Usuario.sucursal`` es para
        # administradores y clientes.
        esp = Especialista.objects.get(usuario__username="esp.nuevo")
        self.assertEqual(esp.sucursal_base, self.suc_sur)


    def test_specialist_creation_requires_ci(self):
        """Crear especialista sin CI debe devolver error de validacion."""
        url = '/api/admin/equipo/crear/'
        payload = {
            "username": "esp.sinci",
            "password": "password123",
            "primerNombre": "Mario",
            "apellidoPaterno": "Rojas",
            "ci": "",
            "telefono": "700000",
            "fechaNacimiento": "1990-01-01",
            "specialtyIds": []
        }

        response = self.client_sur.post(url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        errors = response.json().get('errors', {})
        self.assertIn('ci', errors)

    def test_main_admin_can_choose_branch_for_specialist(self):
        """Admin General puede elegir cualquier sucursal para un especialista."""
        url = '/api/admin/equipo/crear/'
        payload = {
            "username": "esp.gral",
            "password": "password123",
            "primerNombre": "Ana",
            "apellidoPaterno": "Lopez",
            "ci": "654321",
            "telefono": "799999",
            "fechaNacimiento": "1990-01-01",
            "branchId": self.suc_sur.id, # Elige Sur aunque el sea de Norte
            "specialtyIds": []
        }
        
        response = self.client_gral.post(url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 201, response.content)
        
        esp = Especialista.objects.get(usuario__username="esp.gral")
        self.assertEqual(esp.sucursal_base, self.suc_sur)
