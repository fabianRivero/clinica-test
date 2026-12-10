"""Tests for the load_clinic_data management command.

The command loads a clinic's real baseline (branches, administrators,
treatments, specialists and medical-record templates) from a JSON file.
It is dry-run by default and idempotent on every write.
"""

import io
import json
import tempfile
from decimal import Decimal
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from accounts.models import Rol, Usuario
from catalogs.models import (
    GravedadAlergia,
    GrupoOpciones,
    Maquinaria,
    OpcionCatalogo,
    ProcEstetico,
    ProcEsteticosTipo,
    ProductoAlergia,
    Sector,
    ServicioConfig,
    Sucursal,
    TipoAlergia,
    TipoServicio,
)
from clinical.models import FichaCampo, FichaSeccion
from operations.models import (
    AgendaHabitualDia,
    AgendaHabitualEspecialista,
    TabletKiosko,
)
from staff.models import Especialidad, Especialista, EspecialistaEspecialidad


#: A data migration creates this default branch, so every test database
#: starts with it. The loader demotes it when the file names a principal.
DEFAULT_BRANCH = "Sede Principal"


def _payload(**overrides):
    """A complete, valid clinic payload. Overrides replace top-level keys."""
    payload = {
        "sucursales": [
            {
                "nombre": "Sede Central",
                "ciudad": "La Paz",
                "direccion": "Av. Siempre Viva 742",
                "es_principal": True,
                "administradores": [
                    {
                        "username": "admin.central",
                        "primer_nombre": "Nataly",
                        "apellido_paterno": "Ferrufino",
                        "email": "admin@aestheticandclinic.com",
                    }
                ],
            },
            {
                "nombre": "Sucursal Norte",
                "ciudad": "Santa Cruz",
                "direccion": "Calle Juncal 45",
                "es_principal": False,
                "administradores": [
                    {
                        "username": "admin.norte",
                        "primer_nombre": "Lucia",
                        "apellido_paterno": "Mamani",
                        "email": "lucia@aestheticandclinic.com",
                    }
                ],
            },
        ],
        "administradores_generales": [],
        "especialidades": [{"nombre": "Dermatologia"}],
        "especialistas": [
            {
                "username": "dr.martinez",
                "primer_nombre": "Carlos",
                "apellido_paterno": "Martinez",
                "email": "carlos@aestheticandclinic.com",
                "ci": "1234567 LP",
                "telefono": "70000000",
                "sucursal_base": "Sede Central",
                "especialidades": ["Dermatologia"],
            }
        ],
        "tipos_procedimiento": [{"tipo": "Laser"}],
        "tratamientos": [
            {
                "tipo_procedimiento": "Laser",
                "proceso": "Depilacion definitiva",
                "sector": "DEP",
                "sector_nombre": "Depilacion",
                "sector_orden": 1,
                "servicios": [
                    {
                        "tipo_servicio": "Tratamiento estetico",
                        "precio_base": "850.00",
                    }
                ],
            },
            {
                "tipo_procedimiento": "Laser",
                "proceso": "Tratamiento de manchas",
                "sector": "MAN",
                "sector_nombre": "Manchas",
                "sector_orden": 2,
                "servicios": [
                    {
                        "tipo_servicio": "Tratamiento estetico",
                        "precio_base": "650.00",
                    }
                ],
            },
            {
                "tipo_procedimiento": "Laser",
                "proceso": "Borrado de tatuajes",
                "sector": "TAT",
                "sector_nombre": "Tatuajes",
                "sector_orden": 3,
                "servicios": [
                    {
                        "tipo_servicio": "Tratamiento estetico",
                        "precio_base": "1500.00",
                    }
                ],
            },
        ],
        "grupos_opciones": [
            {
                "codigo": "SI_NO",
                "nombre": "Si/No",
                "opciones": [
                    {"codigo": "SI", "nombre": "Si", "valor": "1"},
                    {"codigo": "NO", "nombre": "No", "valor": "0"},
                ],
            }
        ],
        "fichas": [
            {
                "proceso": "Depilacion definitiva",
                "secciones": [
                    {
                        "codigo": "PUNTO_D",
                        "nombre": "Datos de depilacion",
                        "orden": 1,
                        "campos": [
                            {
                                "codigo": "TIPO_DEPILACION",
                                "etiqueta": "Tipo de depilacion",
                                "tipo_campo": "TEXTO",
                            },
                            {
                                "codigo": "PROTECTOR_SOLAR",
                                "etiqueta": "Protector solar",
                                "tipo_campo": "SELECCION",
                                "grupo_opciones": "SI_NO",
                                "requerido": True,
                            },
                        ],
                    }
                ],
            },
            {
                "proceso": "Tratamiento de manchas",
                "secciones": [
                    {
                        "codigo": "PUNTO_D",
                        "nombre": "Datos de manchas",
                        "orden": 1,
                        "campos": [
                            {
                                "codigo": "TIPO_DEPILACION",
                                "etiqueta": "Tipo de depilacion",
                                "tipo_campo": "TEXTO",
                            },
                            {
                                "codigo": "PROTECTOR_SOLAR",
                                "etiqueta": "Protector solar",
                                "tipo_campo": "SELECCION",
                                "grupo_opciones": "SI_NO",
                                "requerido": True,
                            },
                        ],
                    }
                ],
            },
            {
                "proceso": "Borrado de tatuajes",
                "secciones": [
                    {
                        "codigo": "PUNTO_E",
                        "nombre": "Datos de tatuajes",
                        "orden": 1,
                        "campos": [
                            {
                                "codigo": "PROFUNDIDAD_TATUAJE",
                                "etiqueta": "Profundidad del tatuaje",
                                "tipo_campo": "SELECCION",
                            }
                        ],
                    }
                ],
            },
        ],
        "alergias": {
            "tipos": [{"nombre": "Cosmetico"}],
            "gravedades": [{"nombre": "Leve"}],
            "productos": [{"nombre": "Latex"}],
        },
    }
    payload.update(overrides)
    return payload


def _run(payload, execute=True):
    """Write the payload to a temp file and invoke the command."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "clinica.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        args = ["load_clinic_data", "--file", str(path)]
        if execute:
            args.append("--execute")
        out = io.StringIO()
        call_command(*args, stdout=out, stderr=out)
        return out.getvalue()


class LoadClinicDataTests(TestCase):
    """The loader reconciles a clinic's real baseline from a JSON file."""

    def test_creates_everything_declared_in_the_payload(self):
        _run(_payload())

        self.assertEqual(Sucursal.objects.count(), 3)
        central = Sucursal.objects.get(nombre="Sede Central")
        self.assertEqual(central.ciudad, "La Paz")
        self.assertEqual(central.direccion, "Av. Siempre Viva 742")
        self.assertTrue(central.es_principal)
        self.assertFalse(Sucursal.objects.get(nombre="Sucursal Norte").es_principal)
        # The default branch is demoted: exactly one principal branch.
        self.assertFalse(Sucursal.objects.get(nombre=DEFAULT_BRANCH).es_principal)

        self.assertEqual(Rol.objects.count(), 4)

        admin = Usuario.objects.get(username="admin.central")
        self.assertEqual(admin.rol.rol, "ADMIN_PRINCIPAL")
        self.assertEqual(admin.sucursal, central)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.is_staff)
        self.assertEqual(admin.primer_nombre, "Nataly")
        self.assertEqual(admin.email, "admin@aestheticandclinic.com")

        branch_admin = Usuario.objects.get(username="admin.norte")
        self.assertEqual(branch_admin.rol.rol, "ADMIN_SUCURSAL")
        self.assertEqual(branch_admin.sucursal, Sucursal.objects.get(nombre="Sucursal Norte"))
        self.assertFalse(branch_admin.is_superuser)

        self.assertEqual(Especialidad.objects.count(), 1)
        especialista = Especialista.objects.get(usuario__username="dr.martinez")
        self.assertEqual(especialista.ci, "1234567 LP")
        self.assertEqual(especialista.telefono, "70000000")
        self.assertEqual(especialista.sucursal_base, central)
        self.assertTrue(especialista.puede_abrir_fichas)
        self.assertEqual(EspecialistaEspecialidad.objects.filter(especialista=especialista).count(), 1)
        self.assertEqual(Usuario.objects.get(username="dr.martinez").rol.rol, "TRABAJADOR")

        tipo = ProcEsteticosTipo.objects.get(tipo="Laser")
        proc = ProcEstetico.objects.get(proceso="Depilacion definitiva")
        self.assertEqual(proc.tipo_p_estetico, tipo)

        servicio = ServicioConfig.objects.get(proc_estetico=proc)
        self.assertEqual(servicio.precio_base, Decimal("850.00"))
        self.assertEqual(servicio.tipo_servicio.tipo, "Tratamiento estetico")
        self.assertEqual(servicio.sector.codigo, "DEP")
        self.assertTrue(servicio.activo)

        grupo = GrupoOpciones.objects.get(codigo="SI_NO")
        self.assertEqual(OpcionCatalogo.objects.filter(grupo=grupo).count(), 2)

        section = FichaSeccion.objects.get(proc_estetico=proc, codigo="PUNTO_D")
        self.assertEqual(section.nombre, "Datos de depilacion")
        self.assertEqual(section.sector.codigo, "DEP")
        self.assertEqual(FichaCampo.objects.filter(seccion=section).count(), 2)

        campo = FichaCampo.objects.get(seccion=section, codigo="PROTECTOR_SOLAR")
        self.assertEqual(campo.etiqueta, "Protector solar")
        self.assertEqual(campo.tipo_campo, FichaCampo.TipoCampo.SELECCION)
        self.assertEqual(campo.grupo_opciones, grupo)
        self.assertTrue(campo.requerido)
        self.assertFalse(campo.es_multiple)
        self.assertTrue(campo.activo)

        self.assertEqual(TipoAlergia.objects.count(), 1)
        self.assertEqual(GravedadAlergia.objects.count(), 1)
        self.assertEqual(ProductoAlergia.objects.count(), 1)

    def test_creates_administrators_without_a_usable_password(self):
        _run(_payload())

        admin = Usuario.objects.get(username="admin.central")
        self.assertFalse(admin.has_usable_password())
        self.assertTrue(admin.must_change_password)

    def test_admin_general_is_not_bound_to_a_branch(self):
        payload = _payload()
        payload["administradores_generales"] = [
            {
                "username": "admin.general",
                "primer_nombre": "Ana",
                "apellido_paterno": "Rojas",
                "email": "ana@aestheticandclinic.com",
            }
        ]
        _run(payload)

        general = Usuario.objects.get(username="admin.general")
        self.assertEqual(general.rol.rol, "ADMIN_PRINCIPAL")
        self.assertIsNone(general.sucursal)
        self.assertTrue(general.is_superuser)

    def test_is_idempotent(self):
        _run(_payload())
        _run(_payload())

        self.assertEqual(Sucursal.objects.count(), 3)
        self.assertEqual(Usuario.objects.count(), 3)
        self.assertEqual(Especialista.objects.count(), 1)
        self.assertEqual(ProcEstetico.objects.count(), 3)
        self.assertEqual(ServicioConfig.objects.count(), 3)
        self.assertEqual(FichaSeccion.objects.count(), 3)
        self.assertEqual(FichaCampo.objects.count(), 5)
        self.assertEqual(OpcionCatalogo.objects.count(), 2)

    def test_reconciles_existing_rows(self):
        _run(_payload())

        payload = _payload()
        payload["sucursales"][0]["ciudad"] = "El Alto"
        payload["tratamientos"][0]["servicios"][0]["precio_base"] = "900.00"
        _run(payload)

        self.assertEqual(Sucursal.objects.get(nombre="Sede Central").ciudad, "El Alto")
        self.assertEqual(Sucursal.objects.count(), 3)
        self.assertEqual(
            ServicioConfig.objects.get(proc_estetico__proceso="Depilacion definitiva").precio_base,
            Decimal("900.00"),
        )

    def test_dry_run_writes_nothing(self):
        out = _run(_payload(), execute=False)

        self.assertEqual(Sucursal.objects.count(), 1)
        self.assertEqual(Usuario.objects.count(), 0)
        self.assertEqual(FichaCampo.objects.count(), 0)
        self.assertIn("Sede Central", out)

    def test_unknown_role_is_rejected(self):
        payload = _payload()
        payload["sucursales"][0]["administradores"][0]["rol"] = "SUPER_ADMIN"

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(Usuario.objects.count(), 0)
        self.assertEqual(Sucursal.objects.count(), 1)

    def test_unknown_field_type_is_rejected(self):
        payload = _payload()
        payload["fichas"][0]["secciones"][0]["campos"][0]["tipo_campo"] = "ARCHIVO"

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(FichaCampo.objects.count(), 0)

    def test_two_principal_branches_are_rejected(self):
        payload = _payload()
        payload["sucursales"][1]["es_principal"] = True

        with self.assertRaises(CommandError):
            _run(payload)

    def test_ficha_referencing_an_unknown_procedure_is_rejected(self):
        payload = _payload()
        payload["fichas"][0]["proceso"] = "Tratamiento inexistente"

        with self.assertRaises(CommandError):
            _run(payload)

    def test_negative_price_is_rejected(self):
        payload = _payload()
        payload["tratamientos"][0]["servicios"][0]["precio_base"] = "-10.00"

        with self.assertRaises(CommandError):
            _run(payload)

    def test_duplicate_username_is_rejected(self):
        payload = _payload()
        payload["especialistas"][0]["username"] = "admin.central"

        with self.assertRaises(CommandError):
            _run(payload)

    def test_missing_file_is_rejected(self):
        with self.assertRaises(CommandError):
            call_command(
                "load_clinic_data",
                "--file",
                "/nonexistent/clinica.json",
                "--execute",
            )

    def test_invalid_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clinica.json"
            path.write_text("{not json", encoding="utf-8")

            with self.assertRaises(CommandError):
                call_command("load_clinic_data", "--file", str(path), "--execute")

    def test_field_order_is_preserved(self):
        _run(_payload())

        section = FichaSeccion.objects.get(
            proc_estetico__proceso="Depilacion definitiva", codigo="PUNTO_D"
        )
        codigos = list(
            FichaCampo.objects.filter(seccion=section).order_by("orden").values_list("codigo", flat=True)
        )
        self.assertEqual(codigos, ["TIPO_DEPILACION", "PROTECTOR_SOLAR"])

    def test_sector_scoped_section_is_created_without_a_procedure(self):
        payload = _payload()
        payload["fichas"] = [
            {
                "sector": "DEP",
                "secciones": [
                    {
                        "codigo": "PUNTO_COMUN",
                        "nombre": "Datos comunes",
                        "orden": 1,
                        "campos": [
                            {
                                "codigo": "OBSERVACION",
                                "etiqueta": "Observacion",
                                "tipo_campo": "TEXTO",
                            }
                        ],
                    }
                ],
            }
        ]
        _run(payload)

        section = FichaSeccion.objects.get(codigo="PUNTO_COMUN")
        self.assertIsNone(section.proc_estetico)
        self.assertEqual(section.sector.codigo, "DEP")
        self.assertEqual(FichaCampo.objects.filter(seccion=section).count(), 1)

    def test_typeo_servicio_is_created_on_demand(self):
        payload = _payload()
        payload["tratamientos"][0]["servicios"][0]["tipo_servicio"] = "Cirugia estetica"
        _run(payload)

        self.assertTrue(TipoServicio.objects.filter(tipo="Cirugia estetica").exists())

    def test_ficha_file_without_treatments_uses_the_existing_procedure(self):
        """A file with only fichas must reuse the procedure already loaded."""
        payload = _payload()
        _run(payload)

        # Second pass: only the medical-record templates.
        _run({"fichas": payload["fichas"]})

        esperados = {
            "Depilacion definitiva": ("PUNTO_D", "DEP"),
            "Tratamiento de manchas": ("PUNTO_D", "MAN"),
            "Borrado de tatuajes": ("PUNTO_E", "TAT"),
        }
        for proceso, (codigo, sector) in esperados.items():
            section = FichaSeccion.objects.get(
                proc_estetico__proceso=proceso, codigo=codigo
            )
            self.assertEqual(section.sector.codigo, sector)
            campos = list(
                FichaCampo.objects.filter(seccion=section)
                .order_by("orden")
                .values_list("codigo", flat=True)
            )
            declarados = [
                campo["codigo"]
                for ficha in payload["fichas"]
                if ficha["proceso"] == proceso
                for seccion in ficha["secciones"]
                for campo in seccion["campos"]
            ]
            self.assertEqual(campos, declarados)

    def test_maquinaria_block_creates_global_and_branch_scoped_items(self):
        """A machinery item without a branch is global; with one, it is scoped."""
        payload = _payload()
        payload["maquinaria"] = [
            {
                "nombre": "Laser diodo Alma",
                "marca": "Alma",
                "descripcion": "Equipo laser de diodo.",
                "cantidad_total": 2,
                "sucursal": "Sede Central",
            },
            {
                "nombre": "Lampara lupa",
                "marca": "Dazor",
                "cantidad_total": 4,
            },
        ]
        _run(payload)

        scoped = Maquinaria.objects.get(nombre="Laser diodo Alma")
        self.assertEqual(scoped.sucursal, Sucursal.objects.get(nombre="Sede Central"))
        self.assertEqual(scoped.cantidad_total, 2)
        self.assertEqual(scoped.marca, "Alma")
        self.assertTrue(scoped.activo)

        global_item = Maquinaria.objects.get(nombre="Lampara lupa")
        self.assertIsNone(global_item.sucursal)
        self.assertEqual(global_item.cantidad_total, 4)

    def test_maquinaria_with_a_negative_quantity_is_rejected(self):
        payload = _payload()
        payload["maquinaria"] = [{"nombre": "Equipo roto", "cantidad_total": -1}]

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(Maquinaria.objects.count(), 0)

    def test_maquinaria_pointing_to_an_unknown_branch_is_rejected(self):
        payload = _payload()
        payload["maquinaria"] = [
            {"nombre": "Equipo", "cantidad_total": 1, "sucursal": "Sucursal Fantasma"}
        ]

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(Maquinaria.objects.count(), 0)

    def test_kiosks_block_creates_the_tablet_for_a_branch(self):
        payload = _payload()
        payload["kiosks"] = [
            {
                "codigo": "KIOSKO-COCHABAMBA",
                "nombre": "tablet-cochabamba",
                "sucursal": "Sede Central",
                "clave": "clave-de-prueba",
            }
        ]
        _run(payload)

        kiosk = TabletKiosko.objects.get(codigo="KIOSKO-COCHABAMBA")
        self.assertEqual(kiosk.nombre, "tablet-cochabamba")
        self.assertEqual(kiosk.sucursal, Sucursal.objects.get(nombre="Sede Central"))
        self.assertTrue(kiosk.activo)
        self.assertTrue(kiosk.check_clave("clave-de-prueba"))
        self.assertFalse(kiosk.check_clave("otra-cosa"))

    def test_kiosks_block_rejects_an_unknown_branch(self):
        payload = _payload()
        payload["kiosks"] = [
            {"codigo": "KIOSKO-X", "nombre": "x", "sucursal": "Sucursal Fantasma", "clave": "c"}
        ]

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(TabletKiosko.objects.count(), 0)

    def test_a_new_kiosk_needs_a_clave(self):
        payload = _payload()
        payload["kiosks"] = [{"codigo": "KIOSKO-NUEVO", "nombre": "nuevo"}]

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(TabletKiosko.objects.count(), 0)

    def test_an_existing_kiosk_keeps_its_clave_when_the_file_has_none(self):
        # The tablet already exists with its own secret.
        branch = Sucursal.objects.create(nombre="Sede Central")
        kiosk = TabletKiosko.objects.create(
            codigo="KIOSKO-CENTRAL", nombre="Viejo", sucursal=branch
        )
        kiosk.set_clave("clave-de-prueba")
        kiosk.save()

        payload = _payload()
        payload["kiosks"] = [
            {"codigo": "KIOSKO-CENTRAL", "nombre": "renombrado", "sucursal": "Sede Central"}
        ]
        _run(payload)

        kiosk.refresh_from_db()
        self.assertEqual(kiosk.nombre, "renombrado")
        # The secret was not touched: the file did not carry one.
        self.assertTrue(kiosk.check_clave("clave-de-prueba"))

    def test_eliminar_servicios_removes_the_service_and_its_rows(self):
        """A service the file does not declare is removed with its menu rows."""
        tipo = TipoServicio.objects.create(tipo="Cita de consulta")
        ServicioConfig.objects.create(tipo_servicio=tipo, precio_base=Decimal("40.00"))

        payload = _payload()
        payload["eliminar_servicios"] = ["Cita de consulta"]
        _run(payload)

        self.assertFalse(TipoServicio.objects.filter(tipo="Cita de consulta").exists())
        self.assertEqual(
            ServicioConfig.objects.filter(tipo_servicio__tipo="Cita de consulta").count(), 0
        )
        # The service the file does declare survives.
        self.assertTrue(TipoServicio.objects.filter(tipo="Tratamiento estetico").exists())


    def test_renombrar_tratamientos_keeps_its_ficha_and_price(self):
        """Renaming in place: the file declares the NEW name."""
        _run(_payload())
        proc = ProcEstetico.objects.get(proceso="Depilacion definitiva")
        section = FichaSeccion.objects.get(proc_estetico=proc, codigo="PUNTO_D")

        payload = _payload()
        payload["renombrar_tratamientos"] = [
            {"de": "Depilacion definitiva", "a": "Depilacion laser"}
        ]
        payload["tratamientos"][0]["proceso"] = "Depilacion laser"
        payload["tratamientos"][0]["servicios"][0]["precio_base"] = "750.00"
        _run(payload)

        proc.refresh_from_db()
        self.assertEqual(proc.proceso, "Depilacion laser")
        # The old name is gone and the new one exists exactly once: no
        # duplicate was created next to the renamed treatment.
        self.assertFalse(ProcEstetico.objects.filter(proceso="Depilacion definitiva").exists())
        self.assertEqual(ProcEstetico.objects.filter(proceso="Depilacion laser").count(), 1)
        section.refresh_from_db()
        self.assertEqual(section.proc_estetico, proc)
        self.assertEqual(
            ServicioConfig.objects.get(proc_estetico=proc).precio_base, Decimal("750.00")
        )

    def test_renombrar_tratamientos_rejects_an_unknown_source(self):
        payload = _payload()
        payload["renombrar_tratamientos"] = [{"de": "No existe", "a": "Algo"}]

        with self.assertRaises(CommandError):
            _run(payload)

    def test_a_new_user_can_be_created_with_an_explicit_password(self):
        payload = _payload()
        payload["sucursales"][0]["administradores"][0]["password"] = "clave-inicial-1"
        _run(payload)

        admin = Usuario.objects.get(username="admin.central")
        self.assertTrue(admin.has_usable_password())
        self.assertTrue(admin.check_password("clave-inicial-1"))
        # Even a known password must be replaced at the first login.
        self.assertTrue(admin.must_change_password)

    def test_a_specialist_is_not_staff_and_the_admin_is(self):
        """Only the admin roles may reach the Django admin panel."""
        _run(_payload())

        self.assertTrue(Usuario.objects.get(username="admin.central").is_staff)
        self.assertFalse(Usuario.objects.get(username="dr.martinez").is_staff)
        self.assertFalse(Usuario.objects.get(username="dr.martinez").is_superuser)

    def test_a_user_can_be_created_with_a_birth_date(self):
        payload = _payload()
        payload["sucursales"][0]["administradores"][0]["fechaNacimiento"] = "1990-01-01"
        _run(payload)

        admin = Usuario.objects.get(username="admin.central")
        self.assertEqual(admin.fecha_nacimiento.isoformat(), "1990-01-01")

    def test_an_invalid_birth_date_is_rejected(self):
        payload = _payload()
        payload["sucursales"][0]["administradores"][0]["fechaNacimiento"] = "01/01/1990"

        with self.assertRaises(CommandError):
            _run(payload)

    def test_a_field_can_declare_an_option_default(self):
        payload = _payload()
        payload["fichas"][0]["secciones"][0]["campos"][1]["opcionDefecto"] = "NO"
        _run(payload)

        campo = FichaCampo.objects.get(
            seccion__proc_estetico__proceso="Depilacion definitiva",
            codigo="PROTECTOR_SOLAR",
        )
        self.assertIsNotNone(campo.opcion_defecto)
        self.assertEqual(campo.opcion_defecto.codigo, "NO")

    def test_a_field_can_declare_a_text_default(self):
        payload = _payload()
        payload["fichas"][0]["secciones"][0]["campos"][0]["valorDefectoTexto"] = "Sin especificar"
        _run(payload)

        campo = FichaCampo.objects.get(
            seccion__proc_estetico__proceso="Depilacion definitiva",
            codigo="TIPO_DEPILACION",
        )
        self.assertEqual(campo.valor_defecto_texto, "Sin especificar")
        self.assertIsNone(campo.opcion_defecto)

    def test_a_default_option_outside_the_group_is_rejected(self):
        payload = _payload()
        payload["fichas"][0]["secciones"][0]["campos"][1]["opcionDefecto"] = "SUPERFICIAL"

        with self.assertRaises(CommandError):
            _run(payload)

        self.assertEqual(FichaCampo.objects.count(), 0)

    def test_a_second_section_for_the_same_sector_is_rejected(self):
        """The ficha resolves by sector: a second copy of the same section
        under another treatment of that sector would never be shown."""
        payload = _payload()
        payload["tratamientos"].append(
            {
                "tipo_procedimiento": "Laser",
                "proceso": "Depilacion laser",
                "sector": "DEP",
                "sector_nombre": "Depilacion",
                "sector_orden": 1,
                "servicios": [
                    {"tipo_servicio": "Tratamiento estetico", "precio_base": "750.00"}
                ],
            }
        )
        payload["fichas"].append(
            {
                "proceso": "Depilacion laser",
                "secciones": [
                    {
                        "codigo": "PUNTO_D",
                        "nombre": "Otra copia",
                        "orden": 1,
                        "campos": [
                            {
                                "codigo": "TIPO_VELLO",
                                "etiqueta": "Tipo de vello",
                                "tipo_campo": "TEXTO",
                            }
                        ],
                    }
                ],
            }
        )

        with self.assertRaises(CommandError):
            _run(payload)

    def test_group_declared_only_in_the_database_keeps_its_link(self):
        """A file that omits an existing group must not wipe the link."""
        GrupoOpciones.objects.create(codigo="Piel", nombre="Tipo de piel")
        GrupoOpciones.objects.create(codigo="SI_NO", nombre="Si / No")
        payload = _payload()
        payload["grupos_opciones"] = []
        payload["fichas"][0]["secciones"][0]["campos"][1]["grupo_opciones"] = "PIEL"

        _run(payload)

        campo = FichaCampo.objects.get(
            seccion__proc_estetico__proceso="Depilacion definitiva",
            codigo="PROTECTOR_SOLAR",
        )
        self.assertIsNotNone(campo.grupo_opciones)
        # The existing group is reused as-is: its own codigo is kept.
        self.assertEqual(campo.grupo_opciones.codigo, "Piel")

        # The other section keeps the group that was already in the database.
        otra = FichaCampo.objects.get(
            seccion__proc_estetico__proceso="Tratamiento de manchas",
            codigo="PROTECTOR_SOLAR",
        )
        self.assertEqual(otra.grupo_opciones.codigo, "SI_NO")


class ClinicDataConsultasTests(TestCase):
    """``consultas`` declares the procedure-less services.

    The prospect booking flow looks up a service with NO procedure
    (``_medical_appointment_service_config``): a prospect has no medical
    procedure to book yet. Without one of these the "Agendar cita" button
    answers 400.
    """

    def test_consultas_creates_a_service_without_procedure(self):
        payload = _payload()
        payload["consultas"] = [
            {
                "tipo_servicio": "Cita de consulta",
                "precio_base": "40.00",
                "activo": True,
            }
        ]
        _run(payload)

        servicio = ServicioConfig.objects.get(
            tipo_servicio__tipo="Cita de consulta",
            proc_estetico__isnull=True,
        )
        self.assertEqual(servicio.precio_base, Decimal("40.00"))
        self.assertTrue(servicio.activo)
        self.assertIsNone(servicio.sector_id)

    def test_the_consultation_is_what_the_prospect_booking_finds(self):
        payload = _payload()
        payload["consultas"] = [
            {
                "tipo_servicio": "Cita de consulta",
                "precio_base": "40.00",
                "activo": True,
            }
        ]
        _run(payload)

        from config.api_views import _medical_appointment_service_config

        service_config = _medical_appointment_service_config()
        self.assertIsNotNone(service_config)
        self.assertEqual(service_config.tipo_servicio.tipo, "Cita de consulta")
        self.assertIsNone(service_config.proc_estetico_id)

    def test_loading_twice_does_not_duplicate_the_consultation(self):
        payload = _payload()
        payload["consultas"] = [
            {
                "tipo_servicio": "Cita de consulta",
                "precio_base": "40.00",
                "activo": True,
            }
        ]
        _run(payload)
        _run(payload)

        self.assertEqual(
            ServicioConfig.objects.filter(
                tipo_servicio__tipo="Cita de consulta", proc_estetico__isnull=True
            ).count(),
            1,
        )

    def test_a_consultation_without_precio_is_rejected(self):
        payload = _payload()
        payload["consultas"] = [{"tipo_servicio": "Cita de consulta"}]

        with self.assertRaises(CommandError):
            _run(payload)

    def test_a_consultation_without_tipo_de_servicio_is_rejected(self):
        payload = _payload()
        payload["consultas"] = [{"precio_base": "40.00"}]

        with self.assertRaises(CommandError):
            _run(payload)

    def test_the_same_consultation_cannot_be_declared_twice(self):
        payload = _payload()
        payload["consultas"] = [
            {"tipo_servicio": "Cita de consulta", "precio_base": "40.00"},
            {"tipo_servicio": "Cita de consulta", "precio_base": "130.00"},
        ]

        with self.assertRaises(CommandError):
            _run(payload)


class ClinicDataAgendaTests(TestCase):
    """``agenda`` declares the habitual schedule of a specialist.

    Without a habitual agenda a branch has no available dates, so the
    prospect booking calendar comes up empty.
    """

    AGENDA = {
        "dias": ["lunes", "martes", "miercoles", "jueves", "viernes"],
        "hora_inicio": "08:00",
        "hora_fin": "18:00",
    }

    def _payload_with_agenda(self, agenda=None):
        payload = _payload()
        especialista = payload["especialistas"][0]
        if agenda is not False:
            especialista["agenda"] = self.AGENDA if agenda is None else agenda
        return payload

    def test_agenda_creates_the_habitual_schedule(self):
        _run(self._payload_with_agenda())

        habit = AgendaHabitualEspecialista.objects.get(
            especialista__usuario__username="dr.martinez"
        )
        self.assertEqual(habit.hora_inicio.strftime("%H:%M"), "08:00")
        self.assertEqual(habit.hora_fin.strftime("%H:%M"), "18:00")
        self.assertTrue(habit.activo)
        self.assertEqual(habit.sucursal.nombre, "Sede Central")

    def test_the_days_are_monday_to_friday(self):
        _run(self._payload_with_agenda())

        habit = AgendaHabitualEspecialista.objects.get(
            especialista__usuario__username="dr.martinez"
        )
        dias = list(habit.dias.values_list("dia_semana", flat=True).order_by("dia_semana"))
        # DiaSemana: 0 = domingo .. 6 = sabado.
        self.assertEqual(dias, [1, 2, 3, 4, 5])

    def test_the_days_also_accept_the_numbers(self):
        _run(self._payload_with_agenda({"dias": [1, 2, 3, 4, 5], "hora_inicio": "09:00", "hora_fin": "17:00"}))

        habit = AgendaHabitualEspecialista.objects.get(
            especialista__usuario__username="dr.martinez"
        )
        dias = list(habit.dias.values_list("dia_semana", flat=True).order_by("dia_semana"))
        self.assertEqual(dias, [1, 2, 3, 4, 5])
        self.assertEqual(habit.hora_inicio.strftime("%H:%M"), "09:00")

    def test_a_specialist_without_agenda_gets_no_schedule(self):
        _run(self._payload_with_agenda(agenda=False))

        self.assertFalse(
            AgendaHabitualEspecialista.objects.filter(
                especialista__usuario__username="dr.martinez"
            ).exists()
        )

    def test_loading_twice_does_not_duplicate_the_days(self):
        _run(self._payload_with_agenda())
        _run(self._payload_with_agenda())

        habit = AgendaHabitualEspecialista.objects.get(
            especialista__usuario__username="dr.martinez"
        )
        self.assertEqual(habit.dias.count(), 5)

    def test_an_unknown_weekday_is_rejected(self):
        payload = self._payload_with_agenda(
            {"dias": ["lunes", "fundia"], "hora_inicio": "08:00", "hora_fin": "18:00"}
        )
        with self.assertRaises(CommandError):
            _run(payload)

    def test_the_agenda_needs_its_days(self):
        payload = self._payload_with_agenda(
            {"hora_inicio": "08:00", "hora_fin": "18:00"}
        )
        with self.assertRaises(CommandError):
            _run(payload)

    def test_the_agenda_needs_its_hours(self):
        payload = self._payload_with_agenda({"dias": ["lunes"]})
        with self.assertRaises(CommandError):
            _run(payload)

    def test_hora_fin_must_be_after_hora_inicio(self):
        payload = self._payload_with_agenda(
            {"dias": ["lunes"], "hora_inicio": "18:00", "hora_fin": "08:00"}
        )
        with self.assertRaises(CommandError):
            _run(payload)

    def test_an_invalid_hour_is_rejected(self):
        payload = self._payload_with_agenda(
            {"dias": ["lunes"], "hora_inicio": "8am", "hora_fin": "18:00"}
        )
        with self.assertRaises(CommandError):
            _run(payload)
