"""Load a clinic's real baseline from a JSON data file.

``seed_client_baseline`` ships a *demo* catalog: three sample treatments
with placeholder prices, a sample admin and no medical-record templates.
A real clinic needs its own menu, its own staff and its own medical-record
templates per treatment.

This module reconciles that baseline from a JSON file, so the clinic data
can be reviewed as a document before it touches the database::

    python manage.py load_clinic_data --file /var/lib/clinica/clinica.json

That is a dry run: the whole file is validated and the plan is printed.
Add ``--execute`` to write. Every write is an ``update_or_create`` on the
natural key, so re-running reconciles instead of duplicating, and the whole
load runs inside one transaction owned by the command.

The file never carries passwords. New accounts are created with an unusable
password and ``must_change_password=True``; the principal administrator
issues a temporary password from the admin panel and hands it over out of
band. See ``docs/vps-setup-from-scratch.md`` (seccion 11.1).

Data file shape (every top-level key is optional)::

    {
      "sucursales": [
        {"nombre": "Sede Central", "ciudad": "La Paz",
         "direccion": "Av. Siempre Viva 742", "es_principal": true,
         "administradores": [{"username": "admin.central",
                              "primer_nombre": "Nataly",
                              "apellido_paterno": "Ferrufino",
                              "email": "admin@aestheticandclinic.com"}]}
      ],
      "administradores_generales": [{"username": "admin.general", "...": "..."}],
      "especialidades": [{"nombre": "Dermatologia"}],
      "especialistas": [{"username": "dr.martinez",
                          "sucursal_base": "Sede Central",
                          "especialidades": ["Dermatologia"]}],
      "tipos_procedimiento": [{"tipo": "Laser"}],
      "tratamientos": [{"tipo_procedimiento": "Laser",
                         "proceso": "Depilacion definitiva",
                         "sector": "DEP", "sector_nombre": "Depilacion",
                         "servicios": [{"tipo_servicio": "Tratamiento estetico",
                                         "precio_base": "850.00"}]}],
      "grupos_opciones": [{"codigo": "SI_NO", "nombre": "Si/No",
                           "opciones": [{"codigo": "SI", "nombre": "Si"}]}],
      "consultas": [{"tipo_servicio": "Cita de consulta",
                     "precio_base": "120.00", "activo": True}],
      "fichas": [{"proceso": "Depilacion definitiva",
                  "secciones": [{"codigo": "PUNTO_D", "nombre": "...",
                                 "campos": [{"codigo": "TIPO_DEPILACION",
                                             "etiqueta": "Tipo de depilacion",
                                             "tipo_campo": "TEXTO"}]}]}],
      "alergias": {"tipos": [{"nombre": "Cosmetico"}],
                   "gravedades": [{"nombre": "Leve"}],
                   "productos": [{"nombre": "Latex"}]}
    }
"""

import json
import os
import unicodedata
from datetime import date, time
from decimal import Decimal, InvalidOperation

from django.core.validators import validate_email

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
from operations.models import AgendaHabitualDia, AgendaHabitualEspecialista, TabletKiosko
from staff.models import Especialidad, Especialista, EspecialistaEspecialidad


class ClinicDataError(ValueError):
    """Raised when the clinic data file is invalid.

    The management command translates it into a ``CommandError`` before
    any row is written.
    """


#: Roles the clinic can hold. ``Rol.rol`` is a free-text column, so the
#: loader validates against this list instead of trusting the file.
CANONICAL_ROLES = ("ADMIN_PRINCIPAL", "ADMIN_SUCURSAL", "TRABAJADOR", "CLIENTE")

#: ``FichaCampo.tipo_campo`` accepts the code or the human label.
FIELD_TYPES = {}
for _code, _label in FichaCampo.TipoCampo.choices:
    FIELD_TYPES[_code.upper()] = _code
    FIELD_TYPES[_label.upper()] = _code

#: Weekday names accepted in a specialist's ``agenda.dias``. The values are
#: ``DiaSemana`` codes (0 = Sunday .. 6 = Saturday).
DIAS_SEMANA = {
    "domingo": 0,
    "lunes": 1,
    "martes": 2,
    "miercoles": 3,
    "jueves": 4,
    "viernes": 5,
    "sabado": 6,
}


def _text(entry, key, default=""):
    """Return a trimmed string field, treating ``None`` as the default."""
    value = entry.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def _decimal(entry, key, context):
    """Return a non-negative decimal field or raise with a precise message."""
    raw = entry.get(key)
    if raw is None or raw == "":
        raise ClinicDataError(f"{context}: falta '{key}'.")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ClinicDataError(f"{context}: '{key}' no es un numero valido ({raw!r}).")
    if value < 0:
        raise ClinicDataError(f"{context}: '{key}' no puede ser negativo ({raw!r}).")
    return value


def _hora(entry, key, context):
    """Return a ``HH:MM`` time field or raise with a precise message."""
    raw = _text(entry, key)
    if not raw:
        raise ClinicDataError(f"{context}: falta '{key}'.")
    try:
        horas, _, minutos = raw.partition(":")
        return time(int(horas), int(minutos))
    except (TypeError, ValueError):
        raise ClinicDataError(f"{context}: '{key}' no es una hora valida ({raw!r}).")


def _sin_acentos(value):
    """Lowercase and drop the accents, so 'Miercoles' matches 'miércoles'."""
    normalizado = "".join(
        c for c in unicodedata.normalize("NFD", value) if unicodedata.category(c) != "Mn"
    )
    return normalizado.lower()


def _validate_agenda(raw, context):
    """Validate the optional habitual schedule of a specialist.

    The file may name the weekdays (``"lunes"``) or give the
    ``DiaSemana`` number (1 = Monday .. 5 = Friday).
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ClinicDataError(f"{context}: 'agenda' debe ser un objeto.")
    dias_raw = raw.get("dias")
    if not isinstance(dias_raw, list) or not dias_raw:
        raise ClinicDataError(f"{context}: 'agenda' necesita 'dias'.")
    dias = []
    for item in dias_raw:
        if isinstance(item, bool):
            raise ClinicDataError(f"{context}: dia de la semana invalido ({item!r}).")
        if isinstance(item, int):
            dia = item
        else:
            nombre = _sin_acentos(str(item).strip())
            if nombre not in DIAS_SEMANA:
                raise ClinicDataError(
                    f"{context}: dia de la semana desconocido ({item!r})."
                )
            dia = DIAS_SEMANA[nombre]
        if dia not in range(7):
            raise ClinicDataError(f"{context}: dia de la semana invalido ({item!r}).")
        if dia not in dias:
            dias.append(dia)
    hora_inicio = _hora(raw, "hora_inicio", context)
    hora_fin = _hora(raw, "hora_fin", context)
    if hora_fin <= hora_inicio:
        raise ClinicDataError(
            f"{context}: 'hora_fin' debe ser posterior a 'hora_inicio'."
        )
    return {
        "dias": sorted(dias),
        "hora_inicio": hora_inicio,
        "hora_fin": hora_fin,
    }


def read_payload(path):
    if not os.path.isfile(path):
        raise ClinicDataError(f"No existe el archivo de datos: {path}")
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ClinicDataError(f"El archivo {path} no es JSON valido: {exc}")
    except OSError as exc:
        raise ClinicDataError(f"No se pudo leer {path}: {exc}")
    if not isinstance(payload, dict):
        raise ClinicDataError("El archivo de datos debe contener un objeto JSON en la raiz.")
    return payload

# ------------------------------------------------------------------
# Validation -> plan
# ------------------------------------------------------------------


def build_plan(payload):
    """Validate the whole file and return the reconciled plan.

    Every check that can fail runs here, before a single row is
    written, so a bad file never leaves half a clinic behind.
    """
    plan = {
        "sucursales": [],
        "administradores": [],
        "administradores_generales": [],
        "especialidades": [],
        "especialistas": [],
        "tipos_procedimiento": [],
        "tratamientos": [],
        "grupos_opciones": [],
        "fichas": [],
        "maquinaria": [],
        "eliminar_servicios": [],
        "renombrar_tratamientos": [],
        "kiosks": [],
        "alergias": {"tipos": [], "gravedades": [], "productos": []},
    }

    usernames = {}

    # -- branches ---------------------------------------------------
    branches = payload.get("sucursales") or []
    if not isinstance(branches, list):
        raise ClinicDataError("'sucursales' debe ser una lista.")
    principals = [b for b in branches if isinstance(b, dict) and b.get("es_principal")]
    if len(principals) > 1:
        raise ClinicDataError(
            "Solo una sucursal puede ser principal; declaraste "
            f"{len(principals)}: "
            + ", ".join(_text(b, "nombre", "(sin nombre)") for b in principals)
            + "."
        )
    if branches and not principals:
        raise ClinicDataError(
            "Ninguna sucursal esta marcada como principal. Marca una con "
            "'es_principal': true."
        )

    branch_names = set()
    for raw in branches:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada sucursal debe ser un objeto.")
        nombre = _text(raw, "nombre")
        if not nombre:
            raise ClinicDataError("Falta 'nombre' en una sucursal.")
        if nombre in branch_names:
            raise ClinicDataError(f"La sucursal '{nombre}' esta declarada dos veces.")
        branch_names.add(nombre)

        context = f"Sucursal '{nombre}'"
        admins = raw.get("administradores") or []
        if not isinstance(admins, list):
            raise ClinicDataError(f"{context}: 'administradores' debe ser una lista.")

        admin_entries = []
        for admin_raw in admins:
            if not isinstance(admin_raw, dict):
                raise ClinicDataError(f"{context}: cada administrador debe ser un objeto.")
            entry = _validate_person(admin_raw, context)
            # The administrator of the principal branch IS the clinic's
            # general administrator; the others are branch administrators.
            if not entry["rol"]:
                entry["rol"] = "ADMIN_PRINCIPAL" if raw.get("es_principal") else "ADMIN_SUCURSAL"
            admin_entries.append(entry)
        admin_entries = _validate_usernames(admin_entries, usernames, context)

        plan["sucursales"].append(
            {
                "nombre": nombre,
                "ciudad": _text(raw, "ciudad"),
                "direccion": _text(raw, "direccion"),
                "es_principal": bool(raw.get("es_principal")),
                "administradores": admin_entries,
            }
        )

    # -- general administrators -------------------------------------
    generals_raw = payload.get("administradores_generales") or []
    if not isinstance(generals_raw, list):
        raise ClinicDataError("'administradores_generales' debe ser una lista.")
    generals = []
    for raw in generals_raw:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada administrador general debe ser un objeto.")
        generals.append(_validate_person(raw, "Administrador general"))
    plan["administradores_generales"] = _validate_usernames(
        generals, usernames, "Administrador general"
    )

    # -- specialties -----------------------------------------------
    specialties = []
    for raw in payload.get("especialidades") or []:
        nombre = _text(raw, "nombre") if isinstance(raw, dict) else _text({"nombre": raw}, "nombre")
        if not nombre:
            raise ClinicDataError("Falta 'nombre' en una especialidad.")
        if nombre not in specialties:
            specialties.append(nombre)
    plan["especialidades"] = specialties

    # -- specialists -----------------------------------------------
    specialists_raw = payload.get("especialistas") or []
    if not isinstance(specialists_raw, list):
        raise ClinicDataError("'especialistas' debe ser una lista.")
    specialists = []
    for raw in specialists_raw:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada especialista debe ser un objeto.")
        context = f"Especialista '{_text(raw, 'username', '(sin usuario)')}'"
        person = _validate_person(raw, context)
        person["rol"] = _text(raw, "rol", "TRABAJADOR").upper() or "TRABAJADOR"
        person["ci"] = _text(raw, "ci")
        person["observaciones"] = _text(raw, "observaciones")
        person["puede_abrir_fichas"] = bool(raw.get("puede_abrir_fichas", True))
        person["sucursal_base"] = _text(raw, "sucursal_base")
        person["agenda"] = _validate_agenda(raw.get("agenda"), context)
        person["especialidades"] = [
            _text(s, "nombre") if isinstance(s, dict) else str(s).strip()
            for s in (raw.get("especialidades") or [])
        ]
        if person["sucursal_base"] and person["sucursal_base"] not in branch_names:
            if not Sucursal.objects.filter(nombre=person["sucursal_base"]).exists():
                raise ClinicDataError(
                    f"{context}: la sucursal base '{person['sucursal_base']}' "
                    "no esta declarada ni existe."
                )
        specialists.append(person)
    plan["especialistas"] = _validate_usernames(
        specialists, usernames, "Especialista"
    )

    # -- procedure types ------------------------------------------
    proc_types = []
    for raw in payload.get("tipos_procedimiento") or []:
        tipo = _text(raw, "tipo") if isinstance(raw, dict) else str(raw).strip()
        if not tipo:
            raise ClinicDataError("Falta 'tipo' en tipos_procedimiento.")
        if tipo not in proc_types:
            proc_types.append(tipo)
    plan["tipos_procedimiento"] = proc_types

    # -- treatments ------------------------------------------------
    treatments_raw = payload.get("tratamientos") or []
    if not isinstance(treatments_raw, list):
        raise ClinicDataError("'tratamientos' debe ser una lista.")
    treatments = []
    sector_codes = set()
    for raw in treatments_raw:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada tratamiento debe ser un objeto.")
        proceso = _text(raw, "proceso")
        if not proceso:
            raise ClinicDataError("Falta 'proceso' en un tratamiento.")
        tipo_proc = _text(raw, "tipo_procedimiento")
        if not tipo_proc:
            raise ClinicDataError(f"Tratamiento '{proceso}': falta 'tipo_procedimiento'.")
        if tipo_proc not in proc_types:
            proc_types.append(tipo_proc)

        sector = _text(raw, "sector").upper()
        if sector:
            sector_codes.add(sector)

        services_raw = raw.get("servicios") or []
        if not isinstance(services_raw, list):
            raise ClinicDataError(f"Tratamiento '{proceso}': 'servicios' debe ser una lista.")
        services = []
        for service_raw in services_raw:
            if not isinstance(service_raw, dict):
                raise ClinicDataError(
                    f"Tratamiento '{proceso}': cada servicio debe ser un objeto."
                )
            context = f"Tratamiento '{proceso}'"
            tipo_servicio = _text(service_raw, "tipo_servicio")
            if not tipo_servicio:
                raise ClinicDataError(f"{context}: falta 'tipo_servicio' en un servicio.")
            services.append(
                {
                    "tipo_servicio": tipo_servicio,
                    "precio_base": _decimal(service_raw, "precio_base", context),
                    "activo": bool(service_raw.get("activo", True)),
                }
            )

        treatments.append(
            {
                "proceso": proceso,
                "tipo_procedimiento": tipo_proc,
                "sector": sector,
                "sector_nombre": _text(raw, "sector_nombre"),
                "sector_descripcion": _text(raw, "sector_descripcion"),
                "sector_orden": int(raw.get("sector_orden", 0) or 0),
                "servicios": services,
            }
        )
    plan["tipos_procedimiento"] = proc_types
    plan["tratamientos"] = treatments

    # -- consultation services ----------------------------------------
    # A service with NO procedure attached. It is what the prospect
    # booking flow looks up (``_medical_appointment_service_config``): a
    # prospect has no medical procedure yet, so a consultation is the only
    # thing that can be booked for them. Without one of these the
    # "Agendar cita" button of a prospect answers 400.
    consultas = []
    for raw in payload.get("consultas") or []:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada 'consulta' debe ser un objeto.")
        tipo = _text(raw, "tipo_servicio")
        if not tipo:
            raise ClinicDataError("Falta 'tipo_servicio' en una 'consulta'.")
        if tipo in [c["tipo_servicio"] for c in consultas]:
            raise ClinicDataError(f"La consulta '{tipo}' esta declarada dos veces.")
        consultas.append(
            {
                "tipo_servicio": tipo,
                "precio_base": _decimal(raw, "precio_base", f"consulta '{tipo}'"),
                "activo": bool(raw.get("activo", True)),
            }
        )
    plan["consultas"] = consultas

    # -- option groups ---------------------------------------------
    # Group codes are matched case-insensitively: the project uses uppercase
    # codes, but a group created elsewhere may not, and the loader must
    # reuse it instead of failing or creating a near-duplicate.
    groups = []
    group_codes = {g.codigo.upper() for g in GrupoOpciones.objects.all()}
    for raw in payload.get("grupos_opciones") or []:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada grupo de opciones debe ser un objeto.")
        codigo = _text(raw, "codigo").upper()
        if not codigo:
            raise ClinicDataError("Falta 'codigo' en un grupo de opciones.")
        if codigo in [g["codigo"] for g in groups]:
            raise ClinicDataError(f"El grupo de opciones '{codigo}' esta declarado dos veces.")
        options = []
        for option_raw in raw.get("opciones") or []:
            if not isinstance(option_raw, dict):
                raise ClinicDataError(
                    f"Grupo '{codigo}': cada opcion debe ser un objeto."
                )
            option_codigo = _text(option_raw, "codigo").upper()
            if not option_codigo:
                raise ClinicDataError(f"Grupo '{codigo}': falta 'codigo' en una opcion.")
            options.append(
                {
                    "codigo": option_codigo,
                    "nombre": _text(option_raw, "nombre"),
                    "valor": _text(option_raw, "valor"),
                    "orden": int(option_raw.get("orden", 0) or 0),
                    "activo": bool(option_raw.get("activo", True)),
                }
            )
        groups.append({"codigo": codigo, "nombre": _text(raw, "nombre"), "opciones": options})
        group_codes.add(codigo)
    plan["grupos_opciones"] = groups

    # -- catalog surgery ---------------------------------------------
    # Remove a service (its menu rows go with it) and rename a treatment in
    # place, so the medical-record template attached to it survives. The
    # rename map is needed by the fichas below: they may name the treatment
    # by its old name or its new one.
    eliminar_servicios = []
    for nombre in payload.get("eliminar_servicios") or []:
        nombre = str(nombre).strip()
        if not nombre:
            raise ClinicDataError("'eliminar_servicios' no admite nombres vacios.")
        if nombre not in eliminar_servicios:
            eliminar_servicios.append(nombre)
    plan["eliminar_servicios"] = eliminar_servicios

    renombrar = []
    for raw in payload.get("renombrar_tratamientos") or []:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada 'renombrar_tratamientos' debe ser un objeto.")
        origen = _text(raw, "de")
        destino = _text(raw, "a")
        if not origen or not destino:
            raise ClinicDataError("'renombrar_tratamientos' necesita 'de' y 'a'.")
        renombrar.append({"de": origen, "a": destino})
    plan["renombrar_tratamientos"] = renombrar
    renombres = {item["de"]: item["a"] for item in renombrar}

    # -- medical-record templates ----------------------------------
    fichas_raw = payload.get("fichas") or []
    if not isinstance(fichas_raw, list):
        raise ClinicDataError("'fichas' debe ser una lista.")
    declared_processes = {t["proceso"] for t in treatments}
    sector_por_tratamiento = {t["proceso"]: t["sector"] for t in treatments}
    fichas = []
    secciones_vistas = {}
    for raw in fichas_raw:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada ficha debe ser un objeto.")
        proceso = _text(raw, "proceso")
        sector = _text(raw, "sector").upper()
        sector_code = sector or sector_por_tratamiento.get(proceso, "")
        if not proceso and not sector:
            raise ClinicDataError("Cada ficha necesita 'proceso' o 'sector'.")
        if proceso and proceso not in declared_processes:
            # A treatment that is about to be renamed counts as declared.
            if proceso in renombres:
                pass
            elif not ProcEstetico.objects.filter(proceso=proceso).exists():
                raise ClinicDataError(
                    f"La ficha referencia el proceso '{proceso}', que no esta "
                    "declarado en 'tratamientos' ni existe en la base."
                )
        if sector and sector not in sector_codes:
            if not Sector.objects.filter(codigo=sector).exists():
                raise ClinicDataError(
                    f"La ficha referencia el sector '{sector}', que no esta "
                    "declarado ni existe en la base."
                )
        sections = []
        for section_raw in raw.get("secciones") or []:
            if not isinstance(section_raw, dict):
                raise ClinicDataError("Cada seccion de ficha debe ser un objeto.")
            context = f"Ficha de '{proceso or sector}'"
            codigo = _text(section_raw, "codigo").upper()
            if not codigo:
                raise ClinicDataError(f"{context}: falta 'codigo' en una seccion.")
            # El backend deduplica las secciones por (sector, codigo) y se
            # queda con la MAS ANTIGUA. Si el archivo declara una ficha bajo
            # otro tratamiento del mismo sector, sus campos quedarian en una
            # seccion que nunca se muestra: se avisa en vez de dejar dos
            # copias que confunden.
            if sector_code:
                clave_sector = (sector_code, codigo)
                if clave_sector in secciones_vistas:
                    raise ClinicDataError(
                        f"{context}: el sector '{sector_code}' ya tiene la "
                        f"seccion '{codigo}' declarada bajo el tratamiento "
                        f"'{secciones_vistas[clave_sector]}'. La ficha se "
                        "resuelve por sector: no puede haber dos copias."
                    )
                secciones_vistas[clave_sector] = proceso
                sombra = FichaSeccion.objects.filter(
                    sector__codigo=sector_code, codigo=codigo
                ).exclude(proc_estetico__proceso=proceso).first()
                if sombra is not None:
                    ya_de = (
                        sombra.proc_estetico.proceso
                        if sombra.proc_estetico
                        else "(sin tratamiento)"
                    )
                    raise ClinicDataError(
                        f"{context}: la seccion '{codigo}' del sector "
                        f"'{sector_code}' ya existe bajo el tratamiento "
                        f"'{ya_de}'. La ficha se resuelve por sector: declara "
                        "la del tratamiento que ya la tiene."
                    )
            fields = []
            for field_raw in section_raw.get("campos") or []:
                if not isinstance(field_raw, dict):
                    raise ClinicDataError(f"{context}: cada campo debe ser un objeto.")
                field_codigo = _text(field_raw, "codigo").upper()
                if not field_codigo:
                    raise ClinicDataError(f"{context}: falta 'codigo' en un campo.")
                etiqueta = _text(field_raw, "etiqueta")
                if not etiqueta:
                    raise ClinicDataError(f"{context}: falta 'etiqueta' en el campo '{field_codigo}'.")
                raw_type = _text(field_raw, "tipo_campo").upper()
                if raw_type not in FIELD_TYPES:
                    allowed = ", ".join(sorted({v for v in FIELD_TYPES.values()}))
                    raise ClinicDataError(
                        f"{context}: tipo de campo '{raw_type}' desconocido para "
                        f"'{field_codigo}'. Permitidos: {allowed}."
                    )
                tipo = FIELD_TYPES[raw_type]
                group_code = _text(field_raw, "grupo_opciones").upper()
                if group_code and group_code not in group_codes:
                    raise ClinicDataError(
                        f"{context}: el grupo de opciones '{group_code}' del campo "
                        f"'{field_codigo}' no esta declarado ni existe."
                    )
                fields.append(
                    {
                        "codigo": field_codigo,
                        "etiqueta": etiqueta,
                        "tipo_campo": tipo,
                        "grupo_opciones": group_code or None,
                        "requerido": bool(field_raw.get("requerido", False)),
                        "permite_detalle": bool(field_raw.get("permite_detalle", False)),
                        "es_multiple": bool(
                            field_raw.get("es_multiple", tipo == FichaCampo.TipoCampo.MULTISELECCION)
                        ),
                        "orden": int(field_raw.get("orden", 0) or 0),
                        "activo": bool(field_raw.get("activo", True)),
                        # Default del campo: la opcion del grupo (para un
                        # select) o el literal (para un texto). El backend lo
                        # graba cuando la persona lo deja en blanco.
                        "opcion_defecto": _text(field_raw, "opcionDefecto").upper() or None,
                        "valor_defecto_texto": _text(field_raw, "valorDefectoTexto"),
                    }
                )
            sections.append(
                {
                    "codigo": codigo,
                    "nombre": _text(section_raw, "nombre"),
                    "orden": int(section_raw.get("orden", 0) or 0),
                    "activo": bool(section_raw.get("activo", True)),
                    "campos": fields,
                }
            )
        fichas.append({"proceso": proceso, "sector": sector, "secciones": sections})
    plan["fichas"] = fichas

    # -- machinery ---------------------------------------------------
    # An item without a branch is global (visible to the principal admin
    # across branches); one with a branch is scoped to it.
    maquinaria = []
    for raw in payload.get("maquinaria") or []:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada maquinaria debe ser un objeto.")
        nombre = _text(raw, "nombre")
        if not nombre:
            raise ClinicDataError("Falta 'nombre' en una maquinaria.")
        cantidad = raw.get("cantidad_total", 1)
        try:
            cantidad = int(cantidad)
        except (TypeError, ValueError):
            raise ClinicDataError(
                f"Maquinaria '{nombre}': 'cantidad_total' no es un numero entero."
            )
        if cantidad < 0:
            raise ClinicDataError(
                f"Maquinaria '{nombre}': 'cantidad_total' no puede ser negativo."
            )
        sucursal_nombre = _text(raw, "sucursal")
        if sucursal_nombre:
            existe = sucursal_nombre in branch_names or Sucursal.objects.filter(
                nombre=sucursal_nombre
            ).exists()
            if not existe:
                raise ClinicDataError(
                    f"Maquinaria '{nombre}': la sucursal '{sucursal_nombre}' no esta "
                    "declarada ni existe."
                )
        maquinaria.append(
            {
                "nombre": nombre,
                "marca": _text(raw, "marca"),
                "descripcion": _text(raw, "descripcion"),
                "cantidad_total": cantidad,
                "sucursal": sucursal_nombre or None,
                "activo": bool(raw.get("activo", True)),
            }
        )
    plan["maquinaria"] = maquinaria

    # -- tablets ------------------------------------------------------
    kiosks = []
    for raw in payload.get("kiosks") or []:
        if not isinstance(raw, dict):
            raise ClinicDataError("Cada kiosko debe ser un objeto.")
        codigo = _text(raw, "codigo")
        if not codigo:
            raise ClinicDataError("Falta 'codigo' en un kiosko.")
        # The clave is optional: an existing tablet keeps the one it has
        # (the file never has to carry a secret). A NEW tablet needs one.
        clave = _text(raw, "clave")
        sucursal_nombre = _text(raw, "sucursal")
        if sucursal_nombre:
            existe = sucursal_nombre in branch_names or Sucursal.objects.filter(
                nombre=sucursal_nombre
            ).exists()
            if not existe:
                raise ClinicDataError(
                    f"Kiosko '{codigo}': la sucursal '{sucursal_nombre}' no esta "
                    "declarada ni existe."
                )
        kiosks.append(
            {
                "codigo": codigo,
                "nombre": _text(raw, "nombre") or codigo,
                "clave": clave,
                "sucursal": sucursal_nombre or None,
                "activo": bool(raw.get("activo", True)),
            }
        )
    plan["kiosks"] = kiosks

    # -- allergy catalogs -------------------------------------------
    allergies_raw = payload.get("alergias") or {}
    if not isinstance(allergies_raw, dict):
        raise ClinicDataError("'alergias' debe ser un objeto.")
    for key in ("tipos", "gravedades", "productos"):
        entries = allergies_raw.get(key) or []
        if not isinstance(entries, list):
            raise ClinicDataError(f"'alergias.{key}' debe ser una lista.")
        names = []
        for entry in entries:
            nombre = _text(entry, "nombre") if isinstance(entry, dict) else str(entry).strip()
            if not nombre:
                raise ClinicDataError(f"'alergias.{key}': falta 'nombre'.")
            if nombre not in names:
                names.append(nombre)
        plan["alergias"][key] = names

    return plan


def _validate_person(raw, context):
    username = _text(raw, "username")
    if not username:
        raise ClinicDataError(f"{context}: falta 'username'.")
    if " " in username:
        raise ClinicDataError(f"{context}: el username '{username}' no puede tener espacios.")
    email = _text(raw, "email")
    if email:
        try:
            validate_email(email)
        except Exception:
            raise ClinicDataError(f"{context}: el email '{email}' no tiene un formato valido.")
    rol = _text(raw, "rol").upper()
    if rol and rol not in CANONICAL_ROLES:
        raise ClinicDataError(
            f"{context}: el rol '{rol}' no existe. Permitidos: "
            + ", ".join(CANONICAL_ROLES)
            + "."
        )
    fecha_nacimiento = None
    fecha_raw = _text(raw, "fechaNacimiento")
    if fecha_raw:
        try:
            fecha_nacimiento = date.fromisoformat(fecha_raw)
        except ValueError:
            raise ClinicDataError(
                f"{context}: 'fechaNacimiento' debe tener formato YYYY-MM-DD."
            )
    return {
        "username": username,
        "primer_nombre": _text(raw, "primer_nombre"),
        "segundo_nombre": _text(raw, "segundo_nombre"),
        "apellido_paterno": _text(raw, "apellido_paterno"),
        "apellido_materno": _text(raw, "apellido_materno"),
        "email": email,
        "telefono": _text(raw, "telefono"),
        "rol": rol,
        "fecha_nacimiento": fecha_nacimiento,
        # An explicit initial password. It is still marked for change at the
        # first login: whoever set it knows it.
        "password": _text(raw, "password"),
    }


def _validate_usernames(entries, usernames, context):
    for entry in entries:
        username = entry["username"]
        if username in usernames:
            raise ClinicDataError(
                f"{context}: el usuario '{username}' ya fue declarado ({usernames[username]})."
            )
        usernames[username] = context
    return entries

# ------------------------------------------------------------------
# Reporting
# ------------------------------------------------------------------


def report_plan(plan):
    lines = ["Plan de carga:"]
    lines.append("  Sucursales:")
    for branch in plan["sucursales"]:
        mark = " [principal]" if branch["es_principal"] else ""
        lines.append(f"    - {branch['nombre']} ({branch['ciudad']}){mark}")
        for admin in branch["administradores"]:
            lines.append(f"        admin: {admin['username']} ({admin['rol'] or 'ADMIN_SUCURSAL'})")
    for admin in plan["administradores_generales"]:
        lines.append(f"    - admin general: {admin['username']}")

    lines.append("  Especialistas:")
    for person in plan["especialistas"]:
        agenda = person.get("agenda")
        horario = "(sin agenda)"
        if agenda:
            horario = (
                f"{agenda['hora_inicio']:%H:%M}-{agenda['hora_fin']:%H:%M} "
                f"dias: {', '.join(str(d) for d in agenda['dias'])}"
            )
        lines.append(
            f"    - {person['username']} | base: {person['sucursal_base'] or '(sin asignar)'} "
            f"| especialidades: {', '.join(person['especialidades']) or '(ninguna)'} "
            f"| horario: {horario}"
        )

    lines.append("  Tratamientos:")
    for treatment in plan["tratamientos"]:
        prices = ", ".join(
            f"{service['tipo_servicio']} {service['precio_base']}"
            for service in treatment["servicios"]
        )
        lines.append(
            f"    - {treatment['proceso']} ({treatment['tipo_procedimiento']})"
            f" | sector: {treatment['sector'] or '(sin sector)'} | {prices}"
        )

    lines.append("  Fichas medicas:")
    for ficha in plan["fichas"]:
        target = ficha["proceso"] or ficha["sector"]
        total = sum(len(section["campos"]) for section in ficha["secciones"])
        lines.append(
            f"    - {target}: {len(ficha['secciones'])} seccion(es), {total} campo(s)"
        )

    if plan["maquinaria"]:
        lines.append("  Maquinaria:")
        for item in plan["maquinaria"]:
            scope = item["sucursal"] or "global"
            lines.append(
                f"    - {item['nombre']} ({item['marca']}) | x{item['cantidad_total']} | {scope}"
            )

    if plan["consultas"]:
        lines.append("  Consultas (servicios sin procedimiento):")
        for item in plan["consultas"]:
            lines.append(
                f"    - {item['tipo_servicio']} {item['precio_base']}"
                f"{'' if item['activo'] else ' (inactivo)'}"
            )

    if plan["eliminar_servicios"]:
        lines.append("  Servicios a eliminar:")
        for nombre in plan["eliminar_servicios"]:
            lines.append(f"    - {nombre}")

    if plan["renombrar_tratamientos"]:
        lines.append("  Tratamientos a renombrar:")
        for item in plan["renombrar_tratamientos"]:
            lines.append(f"    - {item['de']} -> {item['a']}")

    if plan["kiosks"]:
        lines.append("  Tablets:")
        for item in plan["kiosks"]:
            scope = item["sucursal"] or "sin sucursal"
            lines.append(f"    - {item['codigo']} ({item['nombre']}) | {scope}")

    if plan["grupos_opciones"]:
        lines.append("  Grupos de opciones:")
        for group in plan["grupos_opciones"]:
            lines.append(
                f"    - {group['codigo']}: {len(group['opciones'])} opcion(es)"
            )

    allergy_total = sum(len(values) for values in plan["alergias"].values())
    lines.append(f"  Catalogos de alergia: {allergy_total} entrada(s)")

    return "\n".join(lines)

# ------------------------------------------------------------------
# Apply
# ------------------------------------------------------------------


def sync_agenda(especialista, sucursal_base, agenda):
    """Create or update the habitual schedule of a specialist.

    Without a habitual agenda the branch has no available dates, so the
    prospect booking calendar comes up empty.
    """
    if not agenda:
        return
    habit, _ = AgendaHabitualEspecialista.objects.update_or_create(
        especialista=especialista,
        sucursal=sucursal_base,
        defaults={
            "fecha_inicio": date(2024, 1, 1),
            "fecha_fin": date(2099, 12, 31),
            "hora_inicio": agenda["hora_inicio"],
            "hora_fin": agenda["hora_fin"],
            "activo": True,
            "detalle": (
                f"Horario habitual {agenda['hora_inicio']:%H:%M} - "
                f"{agenda['hora_fin']:%H:%M}"
            ),
        },
    )
    AgendaHabitualDia.objects.filter(agenda=habit).exclude(
        dia_semana__in=agenda["dias"]
    ).delete()
    for dia in agenda["dias"]:
        AgendaHabitualDia.objects.update_or_create(agenda=habit, dia_semana=dia)


def sync_consultas(consultas):
    """Create or update the consultation services.

    A consultation is a service with NO procedure and NO sector attached:
    the prospect booking flow looks for one
    (``_medical_appointment_service_config``) because a prospect has no
    medical procedure to book yet. Kept as a separate function so it can be
    applied on its own, without replaying the whole clinic file.
    """
    for item in consultas:
        tipo_servicio, _ = TipoServicio.objects.get_or_create(
            tipo=item["tipo_servicio"]
        )
        # A demo database can hold several procedure-less rows of the same
        # type (one per seeded price). The first one wins and is reconciled;
        # the rest are stale duplicates and stay inactive.
        servicio = (
            ServicioConfig.objects.filter(
                tipo_servicio=tipo_servicio,
                proc_estetico__isnull=True,
            )
            .order_by("pk")
            .first()
        )
        if servicio is None:
            ServicioConfig.objects.create(
                tipo_servicio=tipo_servicio,
                proc_estetico=None,
                precio_base=item["precio_base"],
                activo=item["activo"],
            )
        else:
            servicio.precio_base = item["precio_base"]
            servicio.activo = item["activo"]
            servicio.sector = None
            servicio.save()


def apply_plan(plan):
    roles = {}
    for code in CANONICAL_ROLES:
        role, _ = Rol.objects.get_or_create(rol=code)
        roles[code] = role

    branches = {}
    for branch in plan["sucursales"]:
        sucursal, _ = Sucursal.objects.update_or_create(
            nombre=branch["nombre"],
            defaults={
                "ciudad": branch["ciudad"],
                "direccion": branch["direccion"],
                "es_principal": branch["es_principal"],
                "activa": True,
            },
        )
        branches[branch["nombre"]] = sucursal

    # Exactly one principal branch: demote every other one.
    principal = next(
        (b["nombre"] for b in plan["sucursales"] if b["es_principal"]),
        None,
    )
    if principal:
        Sucursal.objects.exclude(nombre=principal).update(es_principal=False)

    for branch in plan["sucursales"]:
        sucursal = branches[branch["nombre"]]
        for admin in branch["administradores"]:
            _upsert_usuario(
                admin,
                roles[admin["rol"] or "ADMIN_SUCURSAL"],
                sucursal,
                is_superuser=admin["rol"] == "ADMIN_PRINCIPAL",
            )

    for admin in plan["administradores_generales"]:
        _upsert_usuario(
            admin,
            roles[admin["rol"] or "ADMIN_PRINCIPAL"],
            None,
            is_superuser=True,
        )

    # -- catalog surgery ---------------------------------------------
    # The rename runs BEFORE the treatments below: they are matched by name,
    # so renaming first is what lets the file replace an existing treatment
    # instead of creating a second one next to it.
    for item in plan["renombrar_tratamientos"]:
        proc = ProcEstetico.objects.filter(proceso=item["de"]).first()
        if proc is None:
            raise ClinicDataError(
                f"No se puede renombrar '{item['de']}': el tratamiento no existe."
            )
        if ProcEstetico.objects.filter(proceso=item["a"]).exclude(pk=proc.pk).exists():
            raise ClinicDataError(
                f"No se puede renombrar '{item['de']}': '{item['a']}' ya existe."
            )
        proc.proceso = item["a"]
        proc.save(update_fields=["proceso", "updated_at"])

    for nombre in plan["eliminar_servicios"]:
        tipo = TipoServicio.objects.filter(tipo=nombre).first()
        if tipo is None:
            continue
        # The menu rows point at the service with PROTECT: remove them first.
        ServicioConfig.objects.filter(tipo_servicio_id=tipo.pk).delete()
        tipo.delete()

    # -- catalogs ---------------------------------------------------
    for nombre in plan["especialidades"]:
        Especialidad.objects.get_or_create(nombre=nombre)

    proc_types = {}
    for tipo in plan["tipos_procedimiento"]:
        proc_types[tipo], _ = ProcEsteticosTipo.objects.get_or_create(tipo=tipo)

    sectors = {}
    for treatment in plan["tratamientos"]:
        code = treatment["sector"]
        if not code:
            continue
        nombre = treatment["sector_nombre"] or code
        conflicting = Sector.objects.filter(nombre__iexact=nombre).exclude(codigo=code)
        if conflicting.exists():
            raise ClinicDataError(
                f"El sector '{nombre}' ya existe con el codigo "
                f"'{conflicting.first().codigo}'."
            )
        sector, _ = Sector.objects.update_or_create(
            codigo=code,
            defaults={
                "nombre": nombre,
                "descripcion": treatment["sector_descripcion"],
                "orden": treatment["sector_orden"],
                "activo": True,
            },
        )
        sectors[code] = sector

    procedures = {}
    for treatment in plan["tratamientos"]:
        proc, _ = ProcEstetico.objects.update_or_create(
            tipo_p_estetico_id=proc_types[treatment["tipo_procedimiento"]].pk,
            proceso=treatment["proceso"],
            defaults={"activo": True},
        )
        procedures[treatment["proceso"]] = proc

    for treatment in plan["tratamientos"]:
        proc = procedures[treatment["proceso"]]
        sector = sectors.get(treatment["sector"])
        for service in treatment["servicios"]:
            tipo_servicio, _ = TipoServicio.objects.get_or_create(
                tipo=service["tipo_servicio"]
            )
            existing = ServicioConfig.objects.filter(
                tipo_servicio_id=tipo_servicio.pk, proc_estetico_id=proc.pk
            ).first()
            if existing is None:
                ServicioConfig.objects.create(
                    tipo_servicio=tipo_servicio,
                    proc_estetico=proc,
                    sector=sector,
                    precio_base=service["precio_base"],
                    activo=service["activo"],
                )
            else:
                existing.sector = sector
                existing.precio_base = service["precio_base"]
                existing.activo = service["activo"]
                existing.save()

    # -- consultation services ----------------------------------------
    sync_consultas(plan["consultas"])

    # -- option groups ---------------------------------------------
    groups = {}
    for group in plan["grupos_opciones"]:
        codigo = group["codigo"]
        existing = GrupoOpciones.objects.filter(codigo__iexact=codigo).first()
        if existing is None:
            grupo = GrupoOpciones.objects.create(
                codigo=codigo,
                nombre=group["nombre"] or codigo,
                activo=True,
            )
        else:
            grupo = existing
            grupo.nombre = group["nombre"] or grupo.nombre
            grupo.activo = True
            grupo.save()
        groups[codigo] = grupo
        for option in group["opciones"]:
            OpcionCatalogo.objects.update_or_create(
                grupo_id=grupo.pk,
                codigo=option["codigo"],
                defaults={
                    "nombre": option["nombre"] or option["codigo"],
                    "valor": option["valor"],
                    "orden": option["orden"],
                    "activo": option["activo"],
                },
            )

    # -- machinery ---------------------------------------------------
    for item in plan["maquinaria"]:
        sucursal = branches.get(item["sucursal"]) if item["sucursal"] else None
        if item["sucursal"] and sucursal is None:
            sucursal = Sucursal.objects.filter(nombre=item["sucursal"]).first()
        Maquinaria.objects.update_or_create(
            nombre=item["nombre"],
            sucursal=sucursal,
            defaults={
                "marca": item["marca"],
                "descripcion": item["descripcion"],
                "cantidad_total": item["cantidad_total"],
                "activo": item["activo"],
            },
        )

    # -- tablets ------------------------------------------------------
    for item in plan["kiosks"]:
        sucursal = branches.get(item["sucursal"]) if item["sucursal"] else None
        if item["sucursal"] and sucursal is None:
            sucursal = Sucursal.objects.filter(nombre=item["sucursal"]).first()
        kiosk = TabletKiosko.objects.filter(codigo=item["codigo"]).first()
        if kiosk is None:
            if not item["clave"]:
                raise ClinicDataError(
                    f"Kiosko '{item['codigo']}': es nuevo y necesita 'clave'."
                )
            kiosk = TabletKiosko(codigo=item["codigo"])
        kiosk.nombre = item["nombre"]
        kiosk.sucursal = sucursal
        kiosk.activo = item["activo"]
        if item["clave"]:
            kiosk.set_clave(item["clave"])
        kiosk.save()

    # -- allergy catalogs -------------------------------------------
    allergy_models = {
        "tipos": TipoAlergia,
        "gravedades": GravedadAlergia,
        "productos": ProductoAlergia,
    }
    for key, model in allergy_models.items():
        for nombre in plan["alergias"][key]:
            model.objects.get_or_create(nombre=nombre)

    # -- specialists -------------------------------------------------
    for person in plan["especialistas"]:
        usuario, _ = _upsert_usuario(
            person,
            roles[person["rol"] or "TRABAJADOR"],
            branches.get(person["sucursal_base"]),
            is_superuser=False,
        )
        sucursal_base = branches.get(person["sucursal_base"])
        especialista, _ = Especialista.objects.update_or_create(
            usuario_id=usuario.pk,
            defaults={
                "sucursal_base": sucursal_base,
                "ci": person["ci"],
                "telefono": person["telefono"],
                "observaciones": person["observaciones"],
                "puede_abrir_fichas": person["puede_abrir_fichas"],
            },
        )
        for nombre in person["especialidades"]:
            especialidad, _ = Especialidad.objects.get_or_create(nombre=nombre)
            EspecialistaEspecialidad.objects.update_or_create(
                especialista_id=especialista.pk, especialidad_id=especialidad.pk
            )
        sync_agenda(especialista, sucursal_base, person.get("agenda"))

    # -- medical-record templates -----------------------------------
    procedure_sectors = {
        treatment["proceso"]: treatment["sector"] for treatment in plan["tratamientos"]
    }
    renombres = {
        item["de"]: item["a"] for item in plan["renombrar_tratamientos"]
    }
    for ficha in plan["fichas"]:
        # A ficha may name the treatment by its old name (it is renamed
        # above) or by its new one.
        nombre_proc = renombres.get(ficha["proceso"], ficha["proceso"])
        # The procedure may already exist in the database even when the file
        # does not declare the treatments, so resolve it from there too.
        proc = procedures.get(nombre_proc)
        if proc is None and nombre_proc:
            proc = ProcEstetico.objects.filter(proceso=nombre_proc).first()
        sector_code = ficha["sector"] or procedure_sectors.get(nombre_proc, "")
        if not sector_code and proc is not None:
            servicio = ServicioConfig.objects.filter(
                proc_estetico_id=proc.pk, sector__isnull=False
            ).first()
            sector_code = servicio.sector.codigo if servicio and servicio.sector else ""
        sector = sectors.get(sector_code) or Sector.objects.filter(
            codigo__iexact=sector_code
        ).first()
        if proc is None and sector is None:
            raise ClinicDataError(
                f"La ficha de '{ficha['proceso'] or ficha['sector']}' no tiene "
                "procedimiento ni sector resoluble."
            )
        for order, section in enumerate(ficha["secciones"], start=1):
            defaults = {
                "nombre": section["nombre"] or section["codigo"],
                "orden": section["orden"] or order,
                "activo": section["activo"],
                "sector": sector,
            }
            if proc is not None:
                ficha_seccion, _ = FichaSeccion.objects.update_or_create(
                    proc_estetico_id=proc.pk, codigo=section["codigo"], defaults=defaults
                )
            else:
                ficha_seccion, _ = FichaSeccion.objects.update_or_create(
                    sector_id=sector.pk,
                    proc_estetico=None,
                    codigo=section["codigo"],
                    defaults=defaults,
                )
            for field_order, field in enumerate(section["campos"], start=1):
                # A group declared in the file wins; otherwise fall back to the
                # group already in the database so a partial file never wipes
                # the link between a field and its answers.
                grupo = groups.get(field["grupo_opciones"]) or GrupoOpciones.objects.filter(
                    codigo__iexact=field["grupo_opciones"]
                ).first()
                # El default del campo: la opcion debe pertenecer al grupo
                # del campo (si no, el default seria incoherente).
                opcion_defecto = None
                if field["opcion_defecto"]:
                    if grupo is None:
                        raise ClinicDataError(
                            f"El campo '{field['codigo']}' declara un default de "
                            "opcion pero no tiene grupo de opciones."
                        )
                    opcion_defecto = OpcionCatalogo.objects.filter(
                        grupo_id=grupo.pk, codigo__iexact=field["opcion_defecto"]
                    ).first()
                    if opcion_defecto is None:
                        raise ClinicDataError(
                            f"El default '{field['opcion_defecto']}' del campo "
                            f"'{field['codigo']}' no es una opcion de su grupo."
                        )
                FichaCampo.objects.update_or_create(
                    seccion_id=ficha_seccion.pk,
                    codigo=field["codigo"],
                    defaults={
                        "etiqueta": field["etiqueta"],
                        "tipo_campo": field["tipo_campo"],
                        "es_multiple": field["es_multiple"],
                        "permite_detalle": field["permite_detalle"],
                        "requerido": field["requerido"],
                        "orden": field["orden"] or field_order,
                        "activo": field["activo"],
                        "grupo_opciones": grupo,
                        "opcion_defecto": opcion_defecto,
                        "valor_defecto_texto": field["valor_defecto_texto"],
                    },
                )


def _upsert_usuario(person, role, sucursal, is_superuser):
    """Create or reconcile a user without ever touching a password.

    A brand new account gets an unusable password and
    ``must_change_password=True``: the principal administrator issues a
    temporary password from the admin panel and hands it over out of
    band. An existing account keeps its current password.
    """
    user = Usuario.objects.filter(username=person["username"]).first()
    created = user is None
    if created:
        user = Usuario(username=person["username"])
        user.set_unusable_password()
        user.must_change_password = True

    if person.get("password"):
        # An explicit initial password. It is still flagged for change at
        # the first login: whoever wrote it down knows it.
        user.set_password(person["password"])
        user.must_change_password = True

    user.primer_nombre = person["primer_nombre"]
    user.segundo_nombre = person["segundo_nombre"]
    user.apellido_paterno = person["apellido_paterno"]
    user.apellido_materno = person["apellido_materno"]
    user.email = person["email"]
    user.telefono = person["telefono"]
    user.rol = role
    user.sucursal = sucursal
    user.fecha_nacimiento = person.get("fecha_nacimiento")
    user.is_active = True
    # Only the admin roles get into the Django admin panel; clinical staff
    # and clients work in the app.
    user.is_staff = role.rol in ("ADMIN_PRINCIPAL", "ADMIN_SUCURSAL")
    user.is_superuser = is_superuser
    user.save()
    return user, created

