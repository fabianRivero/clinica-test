import base64
import json
import logging
import os
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import PurePosixPath

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models.fields.files import FieldFile
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.conf import settings
from rest_framework.exceptions import ValidationError as DRFValidationError
from biometric.serializers import enrollment_suspended_payload

from accounts.models import Rol, Usuario
from billing.models import CuotaPlanPago
from billing.models import PagoRealizado
from billing.validators import assert_not_over_payment
from catalogs.models import (
    AntecedenteMedico,
    CirugiaEstetica,
    GradoDeshidratacion,
    GrosorPiel,
    ImplanteInjerto,
    PatologiaCutanea,
    ServicioConfig,
    TipoPiel,
)
from clinical.models import AnalisisEstetico, PatologiaPorAnalisis
from config.api_helpers import (
    admin_required,
    get_user_branch,
    json_response,
    load_payload,
    split_amount,
)
from config.api_views import _prospect_item
from customers.models import (
    Cliente,
    HuellaBiometricaCliente,
    Prospecto,
    ProspectoConversionBorrador,
    ProspectoConversionBorradorDocumento,
)
from biometric.models import BiometricAttempt
from operations.models import Operacion
from clinical.models import (
    FichaAntecedenteMedico,
    FichaCampo,
    FichaCirugiaEstetica,
    FichaClinica,
    FichaClinicaDocumento,
    FichaImplanteInjerto,
    FichaRespuestaCampo,
    FichaRespuestaOpcion,
    FichaSeccion,
)


logger = logging.getLogger(__name__)


def _get_branch_for_scope_check(request):
    """Sucursal para control de alcance en conversiones (sin depender de sesión)."""
    user = request.user
    if user.is_superuser or user.es_admin_principal:
        return None
    return user.sucursal


def _check_cross_city_procedures(request, prospecto=None, cliente=None):
    current_branch = get_user_branch(request)
    if not current_branch or not current_branch.ciudad:
        return None

    # Si es prospecto, buscamos si ya existe como cliente por CI
    if prospecto and not cliente:
        prospect_ci = getattr(prospecto, "ci", "")
        if not prospect_ci:
            return None
        cliente = Cliente.objects.filter(ci=prospect_ci).first()
    
    if not cliente:
        return None

    # Buscamos operaciones activas en otras ciudades
    active_ops = Operacion.objects.filter(
        paciente=cliente,
        estado=Operacion.Estado.EN_PROCESO
    ).exclude(citas_medicas__sucursal__ciudad=current_branch.ciudad).distinct()

    if active_ops.exists():
        other_cities = list(active_ops.values_list("citas_medicas__sucursal__ciudad", flat=True).distinct())
        cities_str = ", ".join([c for c in other_cities if c])
        return f"Atencion: Este paciente tiene procedimientos activos en otra ciudad ({cities_str})."
    
    return None


# Accepted suffixes for the scanned ficha. PDF stays in the list for
# clinics that have a flatbed scanner; the phone-camera path was added
# so branches without a scanner can attach a JPG/PNG/WEBP image of
# the printed ficha instead. Keep this list in sync with
# ``clinical.models.FichaClinicaDocumento.archivo`` validators and
# with the ``accept`` attribute on the wizard's file input.
_ALLOWED_DOCUMENT_SUFFIXES = (".pdf", ".jpg", ".jpeg", ".png", ".webp")


#: A medical record can carry several documents: the signed consent, the
#: analysis, the treatment plan. Five is plenty for a clinical record.
MAX_DOCUMENT_FILES = 5
#: Maximum size of a single document (5 MB).
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024


def _validate_document_files(documents):
    """Return an error response when the documents are not acceptable."""
    if len(documents) > MAX_DOCUMENT_FILES:
        return json_response(
            {
                "detail": (
                    f"No se pueden adjuntar mas de {MAX_DOCUMENT_FILES} documentos "
                    "a la ficha."
                )
            },
            status=400,
        )
    for document in documents:
        filename = (document.name or "").lower()
        if not filename.endswith(_ALLOWED_DOCUMENT_SUFFIXES):
            return json_response(
                {
                    "detail": (
                        "Los documentos adjuntos deben estar en formato PDF o "
                        "imagen (jpg, jpeg, png, webp)."
                    )
                },
                status=400,
            )
        size = getattr(document, "size", 0) or 0
        if size > MAX_DOCUMENT_BYTES:
            return json_response(
                {
                    "detail": (
                        f"El documento '{document.name}' supera el maximo de "
                        f"{MAX_DOCUMENT_BYTES // (1024 * 1024)} MB."
                    )
                },
                status=400,
            )
    return None


def _uploaded_documents(request):
    """Return the documents sent in this request.

    The new key is ``documentos`` (one entry per file). The legacy
    single-file keys are still accepted so a browser tab opened with the
    previous build keeps working.
    """
    documents = list(request.FILES.getlist("documentos"))
    for key in (
        "documento_escaneado",
        "documentoFicha",
        "documento_escaneado_pdf",
        "documentoFichaPdf",
    ):
        single = request.FILES.get(key)
        if single is not None:
            documents.append(single)
    return documents


def _get_document_files(request, draft=None):
    """Return the documents that must be attached to the ficha.

    Takes the ones uploaded in this request and, when the wizard is
    resumed, the ones already stored in the draft.
    """
    documents = _uploaded_documents(request)
    if not documents and draft is not None:
        documents = [
            row.archivo for row in draft.documentos.all() if row.archivo
        ]
    error = _validate_document_files(documents)
    if error:
        return None, error
    return documents, None


def _parse_date(value, field_name, errors, *, required=False):
    raw = (value or "").strip() if isinstance(value, str) else value
    if not raw:
        if required:
            errors[field_name] = "Este campo es obligatorio."
        return None

    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        errors[field_name] = "La fecha no tiene un formato valido."
        return None


def _adjuntar_documentos_a_ficha(ficha, documents):
    """Attach every document to the record, in the record's own folder.

    A document that comes from the request is uploaded straight into
    ``fichas_clinicas/...``. One that comes from the draft (the wizard was
    resumed on another day) is **copied** from the draft's folder: keeping
    the draft's path would file a medical record under the conversion
    prefix, whose access rules belong to the draft, not to the record.
    """
    for index, document in enumerate(documents):
        fila = FichaClinicaDocumento(ficha=ficha, orden=index)
        nombre = os.path.basename(document.name or "")
        if isinstance(document, FieldFile):
            with document.open("rb") as contenido:
                fila.archivo.save(nombre, contenido, save=False)
        else:
            fila.archivo.save(nombre, document.file, save=False)
        fila.save()


def _limpiar_documentos_del_borrador(draft):
    """Delete the draft's documents (rows and stored files).

    The record owns the documents now; the draft's copies are garbage in
    the bucket. The draft itself is deleted at the end of the conversion.
    """
    for fila in list(draft.documentos.all()):
        if fila.archivo:
            fila.archivo.delete(save=False)
    draft.documentos.all().delete()


def _parse_positive_int(value, field_name, errors, *, required=True, min_value=0):
    raw = "" if value is None else str(value).strip()
    if not raw:
        if required:
            errors[field_name] = "Este campo es obligatorio."
        return None

    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        errors[field_name] = "Debes ingresar un numero entero valido."
        return None

    if parsed < min_value:
        errors[field_name] = f"El valor minimo permitido es {min_value}."
        return None

    return parsed


def _parse_decimal(value, field_name, errors, *, required=True, min_value=Decimal("0")):
    raw = "" if value is None else str(value).strip()
    if not raw:
        if required:
            errors[field_name] = "Este campo es obligatorio."
        return None

    try:
        parsed = Decimal(raw)
    except (InvalidOperation, TypeError, ValueError):
        errors[field_name] = "Debes ingresar un monto valido."
        return None

    if parsed < min_value:
        errors[field_name] = f"El valor minimo permitido es {min_value}."
        return None

    return parsed.quantize(Decimal("0.01"))


def _parse_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "si", "sí", "yes", "on"}
    return bool(value)


def _cap(text):
    if not text:
        return ""
    raw = str(text).strip()
    if not raw:
        return ""
    return raw[0].upper() + raw[1:]
def _build_initial_user_data(prospecto):
    return {
        "primerNombre": prospecto.primer_nombre,
        "segundoNombre": prospecto.segundo_nombre,
        "apellidoPaterno": prospecto.apellido_paterno,
        "apellidoMaterno": prospecto.apellido_materno,
        "username": getattr(prospecto, "username", "") or "",
        "email": getattr(prospecto, "email", "") or "",
        "telefono": prospecto.telefono or "",
        "ci": getattr(prospecto, "ci", "") or "",
        "fechaNacimiento": "",
        "nroHijos": 0,
        "direccionDomicilio": "",
        "ocupacion": "",
        "observacionesCliente": prospecto.observaciones or "",
        "hasPassword": False,
    }



def _build_initial_client_user_data(cliente):
    user = cliente.usuario
    return {
        "primerNombre": user.primer_nombre,
        "segundoNombre": user.segundo_nombre,
        "apellidoPaterno": user.apellido_paterno,
        "apellidoMaterno": user.apellido_materno,
        "username": user.username,
        "email": user.email or "",
        "telefono": cliente.telefono or user.username, # Fallback to username if phone is empty
        "ci": cliente.ci,
        "fechaNacimiento": str(cliente.fecha_nacimiento) if cliente.fecha_nacimiento else "",
        "nroHijos": cliente.nro_hijos,
        "direccionDomicilio": cliente.direccion_domicilio,
        "ocupacion": cliente.ocupacion,
        "observacionesCliente": cliente.observaciones,
        "hasPassword": True,
        # ``origen`` — read-only surfaced value per the ``cliente-origen``
        # spec requirement that the perfil modal see the entry-channel
        # tag. The modal cannot write it (write-once contract); this is
        # the only place that re-exposes it on the envelope shape shared
        # by the reactivation draft, the profile-edit response, and the
        # admin client-detail modal hydration.
        "origen": cliente.origen,
    }


def _build_initial_client_medical_data(cliente):
    prioritized_qs = (
        cliente.operaciones.filter(
            estado__in=[Operacion.Estado.EN_PROCESO, Operacion.Estado.FINALIZADA],
            ficha_clinica__isnull=False,
        )
        .select_related("ficha_clinica")
        .order_by("-ficha_clinica__fecha_ficha", "-created_at")
    )

    ultima_operacion = prioritized_qs.first()

    # Fallback legacy: si no hay estados relevantes con ficha, usar cualquier operacion con ficha.
    if not ultima_operacion:
        fallback_qs = (
            cliente.operaciones.filter(ficha_clinica__isnull=False)
            .select_related("ficha_clinica")
            .order_by("-ficha_clinica__fecha_ficha", "-created_at")
        )
        ultima_operacion = fallback_qs.first()

    data = _blank_medical_data()
    
    if ultima_operacion and hasattr(ultima_operacion, "ficha_clinica"):
        ficha = ultima_operacion.ficha_clinica
        logger.warning(
            "[PREFILL] ficha counts antecedentes=%s implantes=%s cirugias=%s",
            ficha.antecedentes.count(),
            ficha.implantes.count(),
            ficha.cirugias.count(),
        )
        
        # Mapear antecedentes
        data["antecedentes"] = [
            {
                "id": f"{ant.pk}",
                "antecedenteId": ant.antecedente_id,
                "tipoAntecedente": ant.tipo_antecedente,
                "detalle": ant.detalle
            }
            for ant in ficha.antecedentes.all()
        ]
        
        # Mapear implantes
        data["implantes"] = [
            {
                "id": f"{imp.pk}",
                "implanteId": imp.implante_id,
                "detalle": imp.detalle
            }
            for imp in ficha.implantes.all()
        ]
        
        # Mapear cirugias
        data["cirugias"] = [
            {
                "id": f"{cir.pk}",
                "cirugiaId": cir.cirugia_id,
                "haceCuantoTiempo": cir.hace_cuanto_tiempo,
                "detalle": cir.detalle
            }
            for cir in ficha.cirugias.all()
        ]

    logger.warning(
        "[PREFILL] mapped data antecedentes=%s implantes=%s cirugias=%s",
        len(data.get("antecedentes", [])),
        len(data.get("implantes", [])),
        len(data.get("cirugias", [])),
    )

    return data


def _build_initial_client_biometric_data(cliente):
    data = _blank_biometric_data()
    if hasattr(cliente, "huella_biometrica") and cliente.huella_biometrica.activo:
        huella = cliente.huella_biometrica
        data["provider"] = huella.proveedor
        if settings.BIOMETRIC_SUSPENDED:
            # Suspended mode: keep metadata but redact the ciphertext template.
            data["template"] = ""
        else:
            template_bytes = bytes(huella.template_biometrico) if huella.template_biometrico else b""
            # Templates are binary (Fernet ciphertext). JSON requires
            # base64 so the frontend can decode and (if needed) hand it
            # back to the agent. Empty template -> empty string.
            data["template"] = base64.b64encode(template_bytes).decode("ascii")
        data["quality"] = huella.calidad_captura
        data["deviceSerial"] = huella.device_serial
        data["consentAccepted"] = huella.consentimiento_aceptado
        data["capturedAt"] = str(huella.fecha_registro)
    return data


def _blank_medical_data():
    return {
        "fechaFicha": str(timezone.localdate()),
        "motivoConsulta": "",
        "observaciones": "",
        "consentimientoAceptado": False,
        "firmaPacienteCi": "",
        "analisisEstetico": {
            "tipoPielId": "",
            "gradoDeshidratacionId": "",
            "grosorPielId": "",
            "patologiaIds": [],
            "alergiasProductos": [],
        },
        "antecedentes": [],
        "implantes": [],
        "cirugias": [],
        "fieldResponses": {},
    }


def _blank_biometric_data():
    return {
        "provider": "MOCK",
        "template": "",
        "quality": 0,
        "deviceSerial": "",
        "consentAccepted": True,
        "capturedAt": "",
    }


def _field_response_has_value(field, response):
    if field.tipo_campo == FichaCampo.TipoCampo.TEXTO:
        return bool((response.get("valueText") or "").strip())
    if field.tipo_campo == FichaCampo.TipoCampo.NUMERO:
        return str(response.get("valueNumber") or "").strip() != ""
    if field.tipo_campo == FichaCampo.TipoCampo.FECHA:
        return bool(str(response.get("valueDate") or "").strip())
    if field.tipo_campo == FichaCampo.TipoCampo.BOOLEANO:
        return response.get("valueBoolean") is not None
    return bool(response.get("optionIds"))


#: Defaults of the shared analysis catalogs, by name (not by id, so the
#: catalogs can be reordered without breaking the default).
DEFAULT_TIPO_PIEL_NOMBRE = "Piel normal"
DEFAULT_GRADO_DESHIDRATACION_NOMBRE = "Leve"
DEFAULT_GROSOR_PIEL_NOMBRE = "Media"


def _field_default_response(field):
    """Return the default answer for a field, or ``None`` when it has none.

    A field with a default is completed by the system when the professional
    leaves it blank, so the step does not block on it.
    """
    if field.opcion_defecto_id:
        return {
            "valueText": "",
            "valueNumber": "",
            "valueDate": "",
            "valueBoolean": None,
            "detail": "",
            "optionIds": [field.opcion_defecto_id],
        }
    if field.valor_defecto_texto:
        return {
            "valueText": field.valor_defecto_texto,
            "valueNumber": "",
            "valueDate": "",
            "valueBoolean": None,
            "detail": "",
            "optionIds": [],
        }
    return None


def _is_effectively_empty_medical_data(medical_data):
    if not medical_data:
        return True

    if not isinstance(medical_data, dict):
        return False

    antecedentes = medical_data.get("antecedentes") or []
    implantes = medical_data.get("implantes") or []
    cirugias = medical_data.get("cirugias") or []
    field_responses = medical_data.get("fieldResponses") or {}

    analisis = medical_data.get("analisisEstetico") or {}
    analisis_vacio = not any(
        [
            analisis.get("tipoPielId"),
            analisis.get("gradoDeshidratacionId"),
            analisis.get("grosorPielId"),
            analisis.get("patologiaIds"),
            analisis.get("alergiasProductos"),
        ]
    )

    return (
        len(antecedentes) == 0
        and len(implantes) == 0
        and len(cirugias) == 0
        and len(field_responses) == 0
        and analisis_vacio
    )


def _serialized_biometric_data(initial_biometric_data, draft):
    """Build the draft's ``biometricData`` payload with suspension redaction.

    Returns a copy of ``initial_biometric_data`` overlaid with the draft's
    stored ``datos_biometria``. When ``BIOMETRIC_SUSPENDED`` is on, the
    template is forced to an empty string so a stale frontend cannot hand
    the ciphertext to an (offline) agent; descriptive metadata is
    preserved.
    """
    payload = {
        **initial_biometric_data,
        **_normalize_biometric_draft_data(draft),
    }
    if settings.BIOMETRIC_SUSPENDED:
        payload["template"] = ""
    return payload


def _serialize_draft(draft):
    # Obtener los datos guardados en el borrador
    saved_user_data = dict(draft.datos_usuario or {})
    saved_user_data.pop("passwordHash", None)
    saved_user_data.pop("codBiometrico", None)
    
    # Determinar si el borrador ya tiene una contraseña (del cliente o puesta por admin)
    has_password = bool((draft.datos_usuario or {}).get("passwordHash"))
    if not has_password and draft.cliente:
        has_password = bool(draft.cliente.usuario.password)

    # Datos iniciales (si es cliente reactivado o prospecto)
    initial_user_data = {}
    if draft.cliente:
        initial_user_data = _build_initial_client_user_data(draft.cliente)
    elif draft.prospecto:
        initial_user_data = _build_initial_user_data(draft.prospecto)
    
    # Combinar: los datos guardados en el borrador sobrescriben los iniciales,
    # excepto si el dato guardado esta vacio.
    user_data = {**initial_user_data}
    for key, val in saved_user_data.items():
        if val not in (None, ""):
            user_data[key] = val
    
    user_data["hasPassword"] = has_password

    logger.warning(
        "[PREFILL] _serialize_draft draft_id=%s cliente_id=%s datos_ficha_type=%s datos_ficha_keys=%s",
        getattr(draft, "id", None),
        getattr(draft, "cliente_id", None),
        type(draft.datos_ficha).__name__,
        list((draft.datos_ficha or {}).keys()) if isinstance(draft.datos_ficha, dict) else None,
    )

    default_medical_data = _blank_medical_data()
    is_empty_medical_data = _is_effectively_empty_medical_data(draft.datos_ficha)

    if draft.cliente and is_empty_medical_data:
        default_medical_data = _build_initial_client_medical_data(draft.cliente)
    else:
        pass  # no historical prefill needed

    saved_medical_data = dict(draft.datos_ficha or {})
    if is_empty_medical_data:
        # Evitar que arreglos vacios del borrador pisen el prefill historico.
        for key in ("antecedentes", "implantes", "cirugias"):
            if not saved_medical_data.get(key):
                saved_medical_data.pop(key, None)
    saved_operation_data = dict(draft.datos_operacion or {})
    # `cuotasTotales` y `sesionesTotales` pueden llegar como None si el admin
    # aun no las definio; en ese caso las devolvemos tal cual para que el
    # front muestre el campo vacio en vez de un "1" que no fue elegido.
    def _load_optional_int(value):
        if value in (None, ""):
            return None
        return int(value or 1)

    cuotas_totales = _load_optional_int(saved_operation_data.get("cuotasTotales"))
    sesiones_totales = _load_optional_int(saved_operation_data.get("sesionesTotales"))
    due_dates = saved_operation_data.get("fechasVencimientoCuotas")
    if due_dates is None:
        legacy_due_date = saved_operation_data.get("primeraFechaVencimiento") or ""
        # Sin numero de cuotas no sembramos fechas por defecto.
        if cuotas_totales is None:
            due_dates = []
        else:
            due_dates = [legacy_due_date] + [""] * max(cuotas_totales - 1, 0)

    medical_data = {
        **default_medical_data,
        **saved_medical_data,
        "analisisEstetico": {
            **default_medical_data["analisisEstetico"],
            **(saved_medical_data.get("analisisEstetico") or {}),
        },
    }
    initial_biometric_data = _blank_biometric_data()
    if not draft.datos_biometria and draft.cliente:
        initial_biometric_data = _build_initial_client_biometric_data(draft.cliente)

    return {
        "currentStep": draft.paso_actual,
        "stepUserCompleted": draft.paso_usuario_completado,
        "stepOperationCompleted": draft.paso_operacion_completado,
        "stepMedicalCompleted": draft.paso_ficha_completado,
        "stepBiometricCompleted": draft.paso_biometria_completado,
        "userData": user_data,
        "operationData": {
            "serviceConfigId": "",
            "zonaGeneral": "",
            "zonaEspecifica": "",
            "precioTotal": "",
            "cuotasTotales": None,
            "sesionesTotales": None,
            "fechaInicio": "",
            "fechaFinal": "",
            "estado": Operacion.Estado.EN_PROCESO,
            "detallesOperacion": "",
            "recomendaciones": "",
            "fechasVencimientoCuotas": [],
            **saved_operation_data,
            "fechasVencimientoCuotas": due_dates,
        },
        "medicalData": medical_data,
        "biometricData": _serialized_biometric_data(initial_biometric_data, draft),
        # Los documentos que el wizard ya subio: el frontend los descarga
        # (por el endpoint del borrador) para poder reenviarlos (y asi no
        # perderlos al guardar de nuevo).
        "documents": [
            {
                "id": documento.pk,
                "name": PurePosixPath(documento.archivo.name).name,
                "url": documento.archivo.name,
            }
            for documento in draft.documentos.all()
            if documento.archivo
        ],
    }


def _serialize_service_configs():
    service_configs = (
        ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico")
        .filter(activo=True)
        .order_by("tipo_servicio__tipo", "proc_estetico__proceso")
    )
    return [
        {
            "id": item.id,
            "label": str(item),
            "serviceType": item.tipo_servicio.tipo,
            "procedureName": item.proc_estetico.proceso if item.proc_estetico else "",
            "procedureId": item.proc_estetico_id,
            "basePrice": f"{item.precio_base:.2f}",
        }
        for item in service_configs
    ]


def _resolve_sector_sections(sector_id):
    """Return the FichaSeccion list for a service resolved by sector.

    The DEP sector has historically housed two PUNTO_D sections
    (depilacion definitiva + manchas) seeded by
    ``clean_baseline.seed_form_configuration``. Both have the same
    ``codigo`` and identical field sets; only the parent
    ``proc_estetico`` differs. When a service resolves its sections
    by sector (e.g. a "Depilacion 2 x 1" promo that points to the
    DEP sector to reuse the canonical ficha medica), only one
    section per ``codigo`` is meaningful — the duplicate would
    surface identical fields in the wizard and confuse the client.

    This helper is the single source of truth for the dedup so the
    serializer (``_serialize_medical_config``) and the validator
    (``_validate_medical_step``) cannot disagree about which
    section is "the canonical one". The ordering
    ``(orden, nombre, id)`` is deterministic: when two sections
    share the same orden and nombre, the lower ``id`` wins, which
    matches the depilacion (id=1) vs manchas (id=2) historical
    convention.

    Returns a list of FichaSeccion instances. Caller is responsible
    for the ``.prefetch_related(...)`` to avoid N+1.
    """
    sections_qs = (
        FichaSeccion.objects
        .filter(sector=sector_id, activo=True)
        .order_by("orden", "nombre", "id")
    )
    seen_codigos = set()
    deduped = []
    for section in sections_qs:
        if section.codigo in seen_codigos:
            continue
        seen_codigos.add(section.codigo)
        deduped.append(section)
    return deduped


def _resolve_sector_campos(sector_id):
    """Return the FichaCampo list for a service resolved by sector.

    Same dedup logic as ``_resolve_sector_sections`` but at the
    field level: keep every field of the first section that appears
    in ``(seccion__id ASC)`` order, skip every field whose
    ``seccion_id`` is a later section. The first-seccion-wins
    ordering MUST match ``_resolve_sector_sections`` so the
    serializer and validator see the same field set; otherwise the
    client can be asked to fill fields the backend considers
    "not in the procedure" (or vice versa) and the wizard refuses
    to advance even when every visible field is filled.

    Returns a list of FichaCampo instances with ``seccion`` and
    ``grupo_opciones`` already selected / prefetched.
    """
    accepted_section_id = None
    deduped = []
    for field in (
        FichaCampo.objects
        .filter(
            seccion__sector=sector_id,
            seccion__activo=True,
            activo=True,
        )
        .select_related("seccion", "grupo_opciones")
        .prefetch_related("grupo_opciones__opciones")
        .order_by("seccion__id", "seccion__orden", "seccion__nombre", "orden", "etiqueta")
    ):
        if accepted_section_id is None:
            accepted_section_id = field.seccion_id
        if field.seccion_id != accepted_section_id:
            continue
        deduped.append(field)
    return deduped


def _serialize_medical_config(service_config):
    shared_config = {
        "antecedentes": [
            {"id": item.id, "nombre": item.nombre}
            for item in AntecedenteMedico.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "implantes": [
            {"id": item.id, "nombre": item.nombre}
            for item in ImplanteInjerto.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "cirugias": [
            {"id": item.id, "nombre": item.nombre}
            for item in CirugiaEstetica.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "tiposPiel": [
            {"id": item.id, "nombre": item.nombre}
            for item in TipoPiel.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "gradosDeshidratacion": [
            {"id": item.id, "nombre": item.nombre}
            for item in GradoDeshidratacion.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "grosoresPiel": [
            {"id": item.id, "nombre": item.nombre}
            for item in GrosorPiel.objects.filter(activo=True).order_by("orden", "nombre")
        ],
        "patologiasCutaneas": [
            {"id": item.id, "nombre": item.nombre}
            for item in PatologiaCutanea.objects.filter(activo=True).order_by("orden", "nombre")
        ],
    }

    if service_config is None:
        return {
            "procedureId": None,
            "procedureName": "",
            "sections": [],
            **shared_config,
        }

    if service_config.sector_id is not None:
        # See ``_resolve_sector_sections`` for the dedup rationale.
        # The helper is the single source of truth shared with the
        # validator so the wizard's view of "valid fields" and the
        # backend's view stay in lockstep.
        sections = _resolve_sector_sections(service_config.sector_id)
        # Re-fetch with the prefetch_related the serializer needs
        # (the helper keeps the call cheap by deferring the join).
        sections = list(
            FichaSeccion.objects
            .filter(pk__in=[s.pk for s in sections])
            .prefetch_related("campos__grupo_opciones__opciones")
            .order_by("orden", "nombre", "id")
        )
    elif service_config.proc_estetico_id is not None:
        sections = list(
            FichaSeccion.objects
            .filter(proc_estetico=service_config.proc_estetico_id, activo=True)
            .prefetch_related("campos__grupo_opciones__opciones")
            .order_by("orden", "nombre", "id")
        )
    else:
        sections = []

    return {
        "procedureId": service_config.proc_estetico_id,
        "procedureName": service_config.proc_estetico.proceso if service_config.proc_estetico else "",
        "sections": [
            {
                "id": section.id,
                "code": section.codigo,
                "name": section.nombre,
                "fields": [
                    {
                        "id": field.id,
                        "code": field.codigo,
                        "label": field.etiqueta,
                        "type": field.tipo_campo,
                        "isMultiple": field.es_multiple,
                        "allowsDetail": field.permite_detalle,
                        "required": field.requerido,
                        "options": [
                            {
                                "id": option.id,
                                "code": option.codigo,
                                "name": option.nombre,
                                "value": option.valor,
                            }
                            for option in (
                                field.grupo_opciones.opciones.filter(activo=True).order_by("orden", "nombre")
                                if field.grupo_opciones_id
                                else []
                            )
                        ],
                    }
                    for field in section.campos.filter(activo=True).order_by("orden", "etiqueta")
                ],
            }
            for section in sections
        ],
        **shared_config,
    }


def _get_draft_convertible(request, prospecto_id=None, cliente_id=None, direct_id=None):
    user = request.user
    branch = _get_branch_for_scope_check(request)
    enforce_branch = bool(branch)

    if prospecto_id:
        prospecto = Prospecto.objects.filter(pk=prospecto_id).first()
        if not prospecto:
            return None, "No encontramos el prospecto solicitado."
        if enforce_branch and prospecto.sucursal_registro_id != branch.id:
            return None, "No tienes permisos para procesar prospectos de otra sucursal."
        if prospecto.estado != Prospecto.Estado.PASAJERO:
            return None, "Este prospecto ya fue procesado."
        draft, _ = ProspectoConversionBorrador.objects.get_or_create(
            prospecto=prospecto,
            defaults={"iniciado_por": request.user}
        )
        return draft, None
    elif cliente_id:
        cliente = Cliente.objects.select_related("usuario", "sucursal_origen").filter(pk=cliente_id).first()
        if not cliente:
            return None, "No encontramos el cliente solicitado."
        if enforce_branch and cliente.usuario.sucursal_id != branch.id:
            return None, "No tienes permisos para procesar clientes de otra sucursal."
        draft, created = ProspectoConversionBorrador.objects.get_or_create(
            cliente=cliente,
            defaults={"iniciado_por": request.user}
        )
        if created:
            # Pre-poblamos el hash de contraseña para reactivacion
            draft.datos_usuario = {"passwordHash": cliente.usuario.password}
            draft.save(update_fields=["datos_usuario"])
        return draft, None
    elif direct_id:
        # Direct client creation flow: resolve by draft PK (when called from a
        # subsequent step endpoint, e.g. paso-1/.../finalizar). The initialize
        # endpoint does not pass direct_id; it creates a fresh (null, null)
        # draft via ``admin_direct_client_initialize`` below.
        draft = ProspectoConversionBorrador.objects.filter(
            pk=direct_id,
            prospecto__isnull=True,
            cliente__isnull=True,
        ).first()
        if not draft:
            return None, "No encontramos el borrador de creacion directa."
        return draft, None
    return None, "Se requiere un ID de prospecto o cliente."


@require_GET
@admin_required
def admin_prospect_conversion_initialize(request, prospecto_id):
    draft, error = _get_draft_convertible(request, prospecto_id=prospecto_id)
    if error:
        return json_response({"detail": error}, status=400)

    warning = _check_cross_city_procedures(request, prospecto=draft.prospecto)

    return json_response(
        {
            "draft": _serialize_draft(draft),
            "crossCityWarning": warning,
            "catalogs": {
                "serviceConfigs": _serialize_service_configs(),
            },
        }
    )


@require_GET
@admin_required
def admin_client_reactivation_initialize(request, cliente_id):
    draft, error = _get_draft_convertible(request, cliente_id=cliente_id)
    if error:
        return json_response({"detail": error}, status=400)

    warning = _check_cross_city_procedures(request, cliente=draft.cliente)
    detail = _admin_conversion_detail(draft)
    detail["crossCityWarning"] = warning

    return json_response(detail)


@require_POST
@admin_required
def admin_direct_client_initialize(request):
    """Create an empty ``ProspectoConversionBorrador(prospecto=None,
    cliente=None, iniciado_por=request.user)`` for the direct client
    creation wizard and return the standard conversion detail payload.

    The draft is attributed to the calling admin so an audit trail exists
    for who kicked off the creation. No branch scope is required: the
    admin's scope branch is resolved at finalize time, the same as
    reactivation.
    """
    draft = ProspectoConversionBorrador.objects.create(
        prospecto=None,
        cliente=None,
        iniciado_por=request.user,
    )
    logger.warning(
        "[DIRECT-CREATE] initialize draft_id=%s admin=%s",
        draft.id,
        getattr(request.user, "username", None),
    )
    # The front-end wizard routes every subsequent step /
    # finalize / cancel request to
    # ``/api/admin/clientes/directo/<int:direct_id>/<step>/``
    # (Django does not infer it from the session). Surface the new
    # draft's PK as a top-level ``draftId`` field so the wizard can
    # stitch the URL family together after ``initialize``. The shared
    # ``_admin_conversion_detail`` helper stays untouched (prospect /
    # reactivation callers do not need it).
    payload = _admin_conversion_detail(draft)
    payload["draftId"] = draft.pk
    return json_response(payload, status=201)


def _serialize_conversion_payload(prospecto, draft):
    service_config = None
    service_config_id = (draft.datos_operacion or {}).get("serviceConfigId")
    if service_config_id:
        service_config = (
            ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico")
            .filter(pk=service_config_id)
            .first()
        )

    return {
        "prospect": _prospect_item(prospecto),
        "draft": _serialize_draft(draft),
        "serviceConfigs": _serialize_service_configs(),
        "operationStates": [
            {"value": value, "label": label}
            for value, label in Operacion.Estado.choices
        ],
        "medicalConfig": _serialize_medical_config(service_config),
    }


def _validate_user_step(payload, draft):
    errors = {}
    primer_nombre = (payload.get("primerNombre") or "").strip()
    apellido_paterno = (payload.get("apellidoPaterno") or "").strip()
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""
    if password == "********":
        password = ""

    if not primer_nombre:
        errors["primerNombre"] = "El primer nombre es obligatorio."
    if not apellido_paterno:
        errors["apellidoPaterno"] = "El apellido paterno es obligatorio."
    
    if not username:
        errors["username"] = "El nombre de usuario es obligatorio."
    else:
        existing_user = Usuario.objects.filter(username=username).first()
        if existing_user:
            # Si es reactivacion de cliente, permitimos su propio username
            is_own_username = draft.cliente and draft.cliente.usuario_id == existing_user.pk
            if not is_own_username:
                errors["username"] = "Ya existe una cuenta con este nombre de usuario."

    ci = (payload.get("ci") or "").strip()
    if ci:
        existing_client = Cliente.objects.filter(ci=ci).first()
        if existing_client:
            is_own_ci = draft.cliente and draft.cliente.pk == existing_client.pk
            if not is_own_ci:
                branch_name = existing_client.usuario.sucursal.nombre if existing_client.usuario.sucursal else "el sistema"
                errors["ci"] = f"Ya existe un cliente registrado con este CI en {branch_name}."

    existing_hash = (draft.datos_usuario or {}).get("passwordHash")
    if not password and not existing_hash:
        errors["password"] = "La contraseña es obligatoria."

    fecha_nacimiento = _parse_date(payload.get("fechaNacimiento"), "fechaNacimiento", errors, required=True)
    nro_hijos = _parse_positive_int(payload.get("nroHijos"), "nroHijos", errors, required=False, min_value=0)

    if errors:
        return None, errors

    return {
        "primerNombre": _cap(primer_nombre),
        "segundoNombre": _cap(payload.get("segundoNombre")),
        "apellidoPaterno": _cap(apellido_paterno),
        "apellidoMaterno": _cap(payload.get("apellidoMaterno")),
        "username": username,
        "email": (payload.get("email") or "").strip(),
        "telefono": (payload.get("telefono") or "").strip(),
        "ci": (payload.get("ci") or "").strip(),
        "fechaNacimiento": fecha_nacimiento.isoformat() if fecha_nacimiento else "",
        "nroHijos": 0 if nro_hijos is None else nro_hijos,
        "direccionDomicilio": _cap(payload.get("direccionDomicilio")),
        "ocupacion": _cap(payload.get("ocupacion")),
        "observacionesCliente": _cap(payload.get("observacionesCliente")),
        "passwordHash": make_password(password) if password else existing_hash,
    }, None


def _validate_operation_step(payload):
    errors = {}

    service_config_id = _parse_positive_int(payload.get("serviceConfigId"), "serviceConfigId", errors, min_value=1)
    precio_total = _parse_decimal(payload.get("precioTotal"), "precioTotal", errors, min_value=Decimal("0.01"))
    # `cuotasTotales` y `fechasVencimientoCuotas` son opcionales en este paso.
    # Si el admin define el numero de cuotas puede dejar las fechas vacias y
    # configurarlas despues; si no define el numero de cuotas, tampoco debe
    # enviar fechas de vencimiento. Aceptamos `0` como "aun sin definir"
    # para que el frontend pueda enviar un campo numerico vacio.
    raw_cuotas_totales = payload.get("cuotasTotales")
    if raw_cuotas_totales in (None, "", 0):
        cuotas_totales = None
    else:
        cuotas_totales = _parse_positive_int(
            raw_cuotas_totales,
            "cuotasTotales",
            errors,
            required=False,
            min_value=1,
        )
    # `sesionesTotales` sigue la misma logica: opcional en este paso,
    # aceptamos `0` como "aun sin definir" (campo numerico vacio del front).
    raw_sesiones_totales = payload.get("sesionesTotales")
    if raw_sesiones_totales in (None, "", 0):
        sesiones_totales = None
    else:
        sesiones_totales = _parse_positive_int(
            raw_sesiones_totales,
            "sesionesTotales",
            errors,
            required=False,
            min_value=1,
        )
    fecha_inicio = _parse_date(payload.get("fechaInicio"), "fechaInicio", errors, required=True)
    today = timezone.localdate()
    fecha_final = _parse_date(payload.get("fechaFinal"), "fechaFinal", errors, required=False)
    estado = (payload.get("estado") or Operacion.Estado.EN_PROCESO).strip()
    if estado not in {choice[0] for choice in Operacion.Estado.choices}:
        errors["estado"] = "El estado seleccionado no es valido."

    zona_general = (payload.get("zonaGeneral") or "").strip()
    if not zona_general:
        errors["zonaGeneral"] = "La zona general es obligatoria."

    zona_especifica = (payload.get("zonaEspecifica") or "").strip()
    if not zona_especifica:
        errors["zonaEspecifica"] = "La zona especifica es obligatoria."

    service_config = None
    if service_config_id:
        service_config = (
            ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico")
            .filter(pk=service_config_id, activo=True)
            .first()
        )
        if not service_config:
            errors["serviceConfigId"] = "Debes seleccionar un servicio activo valido."

    if fecha_inicio and fecha_final and fecha_final < fecha_inicio:
        errors["fechaFinal"] = "La fecha final no puede ser anterior a la fecha de inicio."

    raw_due_dates = payload.get("fechasVencimientoCuotas") or []
    due_dates = []
    seen_due_dates = set()
    # Sin numero de cuotas no aceptamos fechas sueltas; las cuotas se
    # configuraran despues en otro paso.
    if not cuotas_totales and raw_due_dates:
        errors["fechasVencimientoCuotas"] = (
            "No puedes enviar fechas de vencimiento si no defines el numero de cuotas."
        )
    elif cuotas_totales:
        for index, raw_value in enumerate(raw_due_dates):
            parsed_due_date = _parse_date(
                raw_value,
                f"fechasVencimientoCuotas.{index}",
                errors,
                required=False,
            )
            if not parsed_due_date:
                continue
            if parsed_due_date < today:
                errors[f"fechasVencimientoCuotas.{index}"] = (
                    "La fecha de vencimiento debe ser hoy o en el futuro."
                )
            if parsed_due_date in seen_due_dates:
                errors[f"fechasVencimientoCuotas.{index}"] = (
                    "Las fechas de vencimiento no pueden repetirse."
                )
                continue
            seen_due_dates.add(parsed_due_date)
            due_dates.append(parsed_due_date)

    if errors:
        return None, None, errors

    return (
        {
            "serviceConfigId": service_config_id,
            "zonaGeneral": _cap(payload.get("zonaGeneral")),
            "zonaEspecifica": _cap(payload.get("zonaEspecifica")),
            "precioTotal": f"{precio_total:.2f}",
            "cuotasTotales": cuotas_totales,
            "sesionesTotales": sesiones_totales,
            "fechaInicio": fecha_inicio.isoformat() if fecha_inicio else "",
            "fechaFinal": fecha_final.isoformat() if fecha_final else "",
            "estado": estado,
            "detallesOperacion": _cap(payload.get("detallesOperacion")),
            "recomendaciones": _cap(payload.get("recomendaciones")),
            "fechasVencimientoCuotas": [item.isoformat() for item in due_dates],
        },
        service_config,
        None,
    )


def _validate_medical_step(payload, service_config):
    errors = {}
    fecha_ficha_raw = (payload.get("fechaFicha") or "").strip()
    if fecha_ficha_raw:
        fecha_ficha = _parse_date(fecha_ficha_raw, "fechaFicha", errors, required=True)
    else:
        # La fecha de la ficha no bloquea: se toma la de hoy.
        fecha_ficha = timezone.localdate()
    analisis_payload = payload.get("analisisEstetico") or {}

    antecedentes_payload = payload.get("antecedentes") or []
    implantes_payload = payload.get("implantes") or []
    cirugias_payload = payload.get("cirugias") or []
    field_responses = payload.get("fieldResponses") or {}

    tipo_piel_id = _parse_positive_int(
        analisis_payload.get("tipoPielId"),
        "analisisEstetico.tipoPielId",
        errors,
        required=False,
        min_value=1,
    )
    grado_deshidratacion_id = _parse_positive_int(
        analisis_payload.get("gradoDeshidratacionId"),
        "analisisEstetico.gradoDeshidratacionId",
        errors,
        required=False,
        min_value=1,
    )
    grosor_piel_id = _parse_positive_int(
        analisis_payload.get("grosorPielId"),
        "analisisEstetico.grosorPielId",
        errors,
        required=False,
        min_value=1,
    )

    # Los tres catálogos compartidos no bloquean el paso: cuando vienen
    # vacíos se toma el valor por defecto (el más neutro de cada lista).
    if not tipo_piel_id:
        tipo_piel = TipoPiel.objects.filter(nombre=DEFAULT_TIPO_PIEL_NOMBRE, activo=True).first()
        if tipo_piel is None:
            errors["analisisEstetico.tipoPielId"] = (
                f"No hay un tipo de piel por defecto ({DEFAULT_TIPO_PIEL_NOMBRE})."
            )
        else:
            tipo_piel_id = tipo_piel.pk
    if not grado_deshidratacion_id:
        grado = GradoDeshidratacion.objects.filter(
            nombre=DEFAULT_GRADO_DESHIDRATACION_NOMBRE, activo=True
        ).first()
        if grado is None:
            errors["analisisEstetico.gradoDeshidratacionId"] = (
                f"No hay un grado de deshidratacion por defecto "
                f"({DEFAULT_GRADO_DESHIDRATACION_NOMBRE})."
            )
        else:
            grado_deshidratacion_id = grado.pk
    if not grosor_piel_id:
        grosor = GrosorPiel.objects.filter(
            nombre=DEFAULT_GROSOR_PIEL_NOMBRE, activo=True
        ).first()
        if grosor is None:
            errors["analisisEstetico.grosorPielId"] = (
                f"No hay un grosor de piel por defecto ({DEFAULT_GROSOR_PIEL_NOMBRE})."
            )
        else:
            grosor_piel_id = grosor.pk

    if tipo_piel_id and not TipoPiel.objects.filter(pk=tipo_piel_id, activo=True).exists():
        errors["analisisEstetico.tipoPielId"] = "El tipo de piel seleccionado no existe."
    if grado_deshidratacion_id and not GradoDeshidratacion.objects.filter(pk=grado_deshidratacion_id, activo=True).exists():
        errors["analisisEstetico.gradoDeshidratacionId"] = "El grado de deshidratacion seleccionado no existe."
    if grosor_piel_id and not GrosorPiel.objects.filter(pk=grosor_piel_id, activo=True).exists():
        errors["analisisEstetico.grosorPielId"] = "El grosor de piel seleccionado no existe."

    patologia_ids = []
    seen_patologia_ids = set()
    for raw_patologia_id in analisis_payload.get("patologiaIds") or []:
        patologia_id = _parse_positive_int(
            raw_patologia_id,
            "analisisEstetico.patologiaIds",
            errors,
            min_value=1,
        )
        if not patologia_id:
            continue
        if patologia_id in seen_patologia_ids:
            continue
        if not PatologiaCutanea.objects.filter(pk=patologia_id, activo=True).exists():
            errors["analisisEstetico.patologiaIds"] = "Una patologia seleccionada ya no esta disponible."
            continue
        seen_patologia_ids.add(patologia_id)
        patologia_ids.append(patologia_id)

    # Lista libre de productos a los que el cliente es alergico. Cada
    # entrada es texto libre (no se obliga a elegir de un catalogo). Se
    # recortan espacios, se descartan strings vacios y se limita cada
    # entrada para evitar abuso del campo. La lista puede llegar vacia
    # sin disparar error — el cliente puede no reportar alergias.
    raw_alergias = analisis_payload.get("alergiasProductos") or []
    alergias_productos_validated = []
    seen_alergias_normalized = set()
    for index, raw_item in enumerate(raw_alergias):
        if not isinstance(raw_item, str):
            errors[f"analisisEstetico.alergiasProductos.{index}"] = (
                "Cada alergia debe ser un texto."
            )
            continue
        cleaned = _cap(raw_item)
        if not cleaned:
            continue
        if len(cleaned) > 120:
            errors[f"analisisEstetico.alergiasProductos.{index}"] = (
                "Cada alergia no puede superar 120 caracteres."
            )
            continue
        normalized = cleaned.lower()
        if normalized in seen_alergias_normalized:
            # Deduplicado silencioso: si la persona escribe dos veces
            # "latex" no hace falta rechazar el borrador, basta con
            # guardar una sola entrada en la lista persistida.
            continue
        seen_alergias_normalized.add(normalized)
        alergias_productos_validated.append(cleaned)

    antecedentes_validated = []
    antecedentes_seen = set()
    for index, item in enumerate(antecedentes_payload):
        # Mandatory if entry exists
        antecedente_id = _parse_positive_int(item.get("antecedenteId"), f"antecedentes.{index}.antecedenteId", errors, required=True, min_value=1)
        tipo_antecedente = (item.get("tipoAntecedente") or "").strip()
        if not tipo_antecedente:
            errors[f"antecedentes.{index}.tipoAntecedente"] = "Este campo es obligatorio."
        elif tipo_antecedente not in {
            FichaAntecedenteMedico.TipoAntecedente.FAMILIAR,
            FichaAntecedenteMedico.TipoAntecedente.PERSONAL,
        }:
            errors[f"antecedentes.{index}.tipoAntecedente"] = "Selecciona un tipo de antecedente valido."
        
        if errors.get(f"antecedentes.{index}.antecedenteId") or errors.get(f"antecedentes.{index}.tipoAntecedente"):
            continue

        antecedente = AntecedenteMedico.objects.filter(pk=antecedente_id, activo=True).first()
        if not antecedente:
            errors[f"antecedentes.{index}.antecedenteId"] = "El antecedente seleccionado no existe."
            continue

        antecedente_key = (antecedente.id, tipo_antecedente)
        if antecedente_key in antecedentes_seen:
            errors[f"antecedentes.{index}.antecedenteId"] = "Este antecedente ya fue agregado para el mismo tipo."
            continue
        
        antecedentes_seen.add(antecedente_key)
        antecedentes_validated.append(
            {
                "antecedenteId": antecedente.id,
                "tipoAntecedente": tipo_antecedente,
                "detalle": (item.get("detalle") or "").strip(),
            }
        )

    implantes_validated = []
    implantes_seen = set()
    for index, item in enumerate(implantes_payload):
        # Mandatory if entry exists
        implante_id = _parse_positive_int(item.get("implanteId"), f"implantes.{index}.implanteId", errors, required=True, min_value=1)
        
        if errors.get(f"implantes.{index}.implanteId"):
            continue

        implante = ImplanteInjerto.objects.filter(pk=implante_id, activo=True).first()
        if not implante:
            errors[f"implantes.{index}.implanteId"] = "El implante seleccionado no existe."
            continue

        if implante.id in implantes_seen:
            errors[f"implantes.{index}.implanteId"] = "Este implante ya fue agregado."
            continue
        
        implantes_seen.add(implante.id)
        implantes_validated.append(
            {
                "implanteId": implante.id,
                "detalle": (item.get("detalle") or "").strip(),
            }
        )

    cirugias_validated = []
    cirugias_seen = set()
    for index, item in enumerate(cirugias_payload):
        # Mandatory if entry exists
        cirugia_id = _parse_positive_int(item.get("cirugiaId"), f"cirugias.{index}.cirugiaId", errors, required=True, min_value=1)
        hace_cuanto_tiempo = (item.get("haceCuantoTiempo") or "").strip()
        if not hace_cuanto_tiempo:
            errors[f"cirugias.{index}.haceCuantoTiempo"] = "Este campo es obligatorio."

        if errors.get(f"cirugias.{index}.cirugiaId") or errors.get(f"cirugias.{index}.haceCuantoTiempo"):
            continue

        cirugia = CirugiaEstetica.objects.filter(pk=cirugia_id, activo=True).first()
        if not cirugia:
            errors[f"cirugias.{index}.cirugiaId"] = "La cirugia seleccionada no existe."
            continue

        if cirugia.id in cirugias_seen:
            errors[f"cirugias.{index}.cirugiaId"] = "Esta cirugia ya fue agregada."
            continue
        
        cirugias_seen.add(cirugia.id)
        cirugias_validated.append(
            {
                "cirugiaId": cirugia.id,
                "haceCuantoTiempo": hace_cuanto_tiempo,
                "detalle": (item.get("detalle") or "").strip(),
            }
        )

    valid_field_ids = set()
    valid_option_ids = {}
    fields_by_id = {}
    if service_config and service_config.sector_id:
        # See ``_resolve_sector_campos`` for the dedup rationale.
        # The helper is the single source of truth shared with the
        # serializer so the wizard's view of "valid fields" and
        # the backend's view stay in lockstep.
        campos_list = _resolve_sector_campos(service_config.sector_id)
    elif service_config and service_config.proc_estetico_id:
        campos_list = list(
            FichaCampo.objects
            .filter(
                seccion__proc_estetico=service_config.proc_estetico_id,
                seccion__activo=True,
                activo=True,
            )
            .select_related("grupo_opciones")
            .prefetch_related("grupo_opciones__opciones")
        )
    else:
        campos_list = []

    for field in campos_list:
        valid_field_ids.add(field.id)
        fields_by_id[field.id] = field
        valid_option_ids[field.id] = set(
            field.grupo_opciones.opciones.filter(activo=True).values_list("id", flat=True)
        ) if field.grupo_opciones_id else set()

    field_responses_validated = {}
    for raw_field_id, item in field_responses.items():
        field_id = _parse_positive_int(raw_field_id, f"fieldResponses.{raw_field_id}", errors, min_value=1)
        if not field_id:
            continue
        if field_id not in valid_field_ids:
            errors[f"fieldResponses.{raw_field_id}"] = "El campo enviado no pertenece al procedimiento seleccionado."
            continue

        field = fields_by_id[field_id]
        option_ids = item.get("optionIds") or []
        cleaned_option_ids = []
        seen_option_ids = set()
        for option_id in option_ids:
            parsed_option_id = _parse_positive_int(option_id, f"fieldResponses.{raw_field_id}.optionIds", errors, min_value=1)
            if parsed_option_id and parsed_option_id not in valid_option_ids.get(field_id, set()):
                errors[f"fieldResponses.{raw_field_id}.optionIds"] = "Una opcion no corresponde al campo seleccionado."
            elif parsed_option_id and parsed_option_id not in seen_option_ids:
                seen_option_ids.add(parsed_option_id)
                cleaned_option_ids.append(parsed_option_id)

        if field.tipo_campo == FichaCampo.TipoCampo.SELECCION and len(cleaned_option_ids) > 1:
            errors[f"fieldResponses.{raw_field_id}.optionIds"] = "Este campo solo acepta una opcion."

        cleaned_response = {
            "valueText": _cap(item.get("valueText")),
            "valueNumber": str(item.get("valueNumber") or "").strip(),
            "valueDate": str(item.get("valueDate") or "").strip(),
            "valueBoolean": bool(item.get("valueBoolean")) if item.get("valueBoolean") is not None else None,
            "detail": (item.get("detail") or "").strip(),
            "optionIds": cleaned_option_ids,
        }
        field_responses_validated[str(field_id)] = cleaned_response

        if not _field_response_has_value(field, cleaned_response) and field.requerido:
            errors[f"fieldResponses.{raw_field_id}.required"] = f"Debes completar el campo {field.etiqueta}."

    # Un campo sin respuesta no bloquea el paso: si el campo es obligatorio
    # se avisa, y si no, se graba su valor por defecto (o queda vacio).
    for field_id, field in fields_by_id.items():
        response = field_responses_validated.get(str(field_id))
        if response and _field_response_has_value(field, response):
            continue
        if field.requerido:
            errors[f"fieldResponses.{field_id}.required"] = f"Debes completar el campo {field.etiqueta}."
            continue
        default = _field_default_response(field)
        if default is None:
            continue
        field_responses_validated[str(field_id)] = default

    if errors:
        return None, errors

    return {
        "fechaFicha": fecha_ficha.isoformat() if fecha_ficha else "",
        "motivoConsulta": _cap(payload.get("motivoConsulta")),
        "observaciones": _cap(payload.get("observaciones")),
        "consentimientoAceptado": _parse_bool(payload.get("consentimientoAceptado")),
        "firmaPacienteCi": (payload.get("firmaPacienteCi") or "").strip(),
        "analisisEstetico": {
            "tipoPielId": str(tipo_piel_id or ""),
            "gradoDeshidratacionId": str(grado_deshidratacion_id or ""),
            "grosorPielId": str(grosor_piel_id or ""),
            "patologiaIds": patologia_ids,
            "alergiasProductos": alergias_productos_validated,
        },
        "antecedentes": antecedentes_validated,
        "implantes": implantes_validated,
        "cirugias": cirugias_validated,
        "fieldResponses": field_responses_validated,
    }, None


def _validate_biometric_step(payload):
    errors = {}
    provider = (payload.get("provider") or "MOCK").strip().upper()
    template = (payload.get("template") or "").strip()
    device_serial = (payload.get("deviceSerial") or "").strip()
    consent_accepted = _parse_bool(payload.get("consentAccepted"))
    captured_at = (payload.get("capturedAt") or "").strip()

    # Phase 2A5: ``externalId`` is the wizard-minted UUID that the
    # frontend persists at capture time (``biometricForm.externalId``).
    # The finalize handler reads it back from
    # ``draft.datos_biometria["externalId"]`` and promotes it to BOTH
    # ``Usuario.biometric_external_id`` AND ``Cliente.external_id`` so the
    # cita verify endpoint can address the cliente by a stable
    # cross-system handle. Optional on the contract: drafts without the
    # field (legacy paths, MOCK_LEGACY templates) keep flowing untouched
    # and the pre_save signal remains the defensive fallback.
    external_id_raw = (payload.get("externalId") or "").strip()
    # Phase 2A4 NO_AGENT placeholder path: when no physical reader is
    # configured for the sucursal, the frontend mints a UUID via
    # ``crypto.randomUUID()`` and calls ``enrollIdentity()`` on the
    # DP4500 host app with ``template_b64=""``. The enroll OK is the
    # canonical capture event for this workstation+session, so a
    # payload that carries an ``externalId`` is allowed to ship
    # ``template=""`` and ``quality=0`` without being rejected. The
    # legacy path (no externalId) still requires a real template with
    # quality >= 60, which is what the MOCK_LEGACY drafts rely on.
    has_external_id = bool(external_id_raw)

    # Quality: legacy path demands a positive integer (>=1); Phase 2A4
    # placeholder path accepts quality=0 because no real capture
    # happened and the DP4500 enroll already validated the event.
    # The minimum floor differs by path, so we compute it from
    # ``has_external_id`` instead of branching the whole parse.
    quality = _parse_positive_int(
        payload.get("quality"),
        "quality",
        errors,
        required=not has_external_id,
        min_value=0 if has_external_id else 1,
    )

    if provider not in {choice[0] for choice in HuellaBiometricaCliente.Proveedor.choices}:
        errors["provider"] = "El proveedor biometrico no es valido."

    # Template + quality floor: only enforced on the legacy path.
    # Phase 2A4 NO_AGENT drafts deliberately carry an empty template
    # and zero quality because the DP4500 enroll is the canonical
    # capture event; downstream code (finalize handler at lines
    # 2205-2237) keys off ``externalId`` for those drafts.
    if not has_external_id:
        if not template:
            errors["template"] = "Debes capturar una huella antes de continuar."
        if quality is not None and quality < 60:
            errors["quality"] = "La calidad simulada debe ser de al menos 60."

    if errors:
        return None, errors

    result = {
        "provider": provider,
        "template": template,
        "quality": quality,
        "deviceSerial": device_serial,
        "consentAccepted": consent_accepted,
        "capturedAt": captured_at,
    }
    # Round-trip the UUID only when the wizard actually supplied one —
    # legacy MOCK drafts that never set ``externalId`` keep the field
    # absent on the persisted draft, matching the pre-Phase 2A5 shape.
    if external_id_raw:
        result["externalId"] = external_id_raw
    return result, None


def _normalize_biometric_draft_data(draft):
    """Return the draft's ``datos_biometria`` with the ``template`` field
    normalized so it can be JSON-serialized.

    Legacy drafts (created when ``template_biometrico`` was a TextField
    and held the literal string "pending-enrollment") and newer drafts
    (which may have a Fernet ciphertext stored as bytes by some paths)
    can both surface here. We coerce any bytes-typed template into a
    base64 ascii string so the JSON encoder doesn't choke.
    """
    data = dict(draft.datos_biometria or {})
    template = data.get("template")
    if isinstance(template, (bytes, bytearray, memoryview)):
        data["template"] = base64.b64encode(bytes(template)).decode("ascii")
    return data


def _admin_conversion_detail(draft):
    prospecto = draft.prospecto
    cliente = draft.cliente

    service_config = None
    service_config_id = (draft.datos_operacion or {}).get("serviceConfigId")
    if service_config_id:
        service_config = (
            ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico")
            .filter(pk=service_config_id)
            .first()
        )

    return {
        "prospect": _prospect_item(prospecto) if prospecto else None,
        "client": {
            "id": cliente.pk,
            "name": cliente.usuario.nombre_completo,
            "ci": cliente.ci,
            "status": cliente.estado_cliente,
        } if cliente else None,
        "draft": _serialize_draft(draft),
        "serviceConfigs": _serialize_service_configs(),
        "operationStates": [
            {"value": value, "label": label}
            for value, label in Operacion.Estado.choices
        ],
        "medicalConfig": _serialize_medical_config(service_config),
    }


@require_GET
@admin_required
def admin_conversion_draft_document(request, documento_id):
    """Serve a document the wizard uploaded in the draft.

    The wizard keeps the files in the draft so a tab left open overnight
    can recover them. The frontend needs their content (to send them
    again when the step is saved) and the bucket does not serve
    cross-origin downloads, so the file travels through the backend,
    with the same authorization the signed URL applies.
    """
    from config.api_views_media import _resolve_authorization_rule

    documento = (
        ProspectoConversionBorradorDocumento.objects.filter(pk=documento_id)
        .select_related("borrador")
        .first()
    )
    if documento is None or not documento.archivo:
        return json_response({"detail": "El documento no existe."}, status=404)

    permitido, _regla, _tipo = _resolve_authorization_rule(
        request.user, documento.archivo.name
    )
    if not permitido:
        return json_response(
            {"detail": "No tienes permisos para acceder a este recurso."},
            status=403,
        )

    nombre = PurePosixPath(documento.archivo.name).name
    try:
        archivo = documento.archivo.open("rb")
    except (FileNotFoundError, OSError):
        return json_response({"detail": "El documento no existe."}, status=404)

    response = StreamingHttpResponse(
        archivo.chunks(),
        content_type=_document_content_type(nombre),
    )
    response["Content-Disposition"] = f'attachment; filename="{nombre}"'
    response["Content-Length"] = documento.archivo.size
    return response


def _document_content_type(nombre):
    """Guess the content type from the file name."""
    extension = PurePosixPath(nombre).suffix.lower()
    return {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(extension, "application/octet-stream")


@require_GET
@admin_required
def admin_prospect_conversion_detail(request, prospecto_id=None, direct_id=None):
    draft, error = _get_draft_convertible(request, prospecto_id=prospecto_id)
    if error:
        return json_response({"detail": error}, status=400)
    payload = _admin_conversion_detail(draft)
    logger.warning(
        "[PREFILL] response(prospect) draft_id=%s antecedentes=%s implantes=%s cirugias=%s",
        getattr(draft, "id", None),
        len((payload.get("medicalData") or {}).get("antecedentes", [])),
        len((payload.get("medicalData") or {}).get("implantes", [])),
        len((payload.get("medicalData") or {}).get("cirugias", [])),
    )
    return json_response(payload)


@require_GET
@admin_required
def admin_client_reactivation_detail(request, cliente_id):
    draft, error = _get_draft_convertible(request, cliente_id=cliente_id)
    if error:
        return json_response({"detail": error}, status=400)
    payload = _admin_conversion_detail(draft)
    logger.warning(
        "[PREFILL] response(client) draft_id=%s cliente_id=%s antecedentes=%s implantes=%s cirugias=%s",
        getattr(draft, "id", None),
        cliente_id,
        len((payload.get("medicalData") or {}).get("antecedentes", [])),
        len((payload.get("medicalData") or {}).get("implantes", [])),
        len((payload.get("medicalData") or {}).get("cirugias", [])),
    )
    return json_response(payload)


@require_POST
@admin_required
def admin_prospect_conversion_cancel(request, prospecto_id=None, cliente_id=None, direct_id=None):
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    draft.delete()
    return json_response({"detail": "El borrador de conversion fue descartado correctamente."})


@require_POST
@admin_required
def admin_prospect_conversion_user_step(request, prospecto_id=None, cliente_id=None, direct_id=None):
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    payload = load_payload(request)
    if payload is None:
        return json_response({"detail": "El cuerpo de la solicitud no es JSON valido."}, status=400)

    user_data, errors = _validate_user_step(payload, draft)
    if errors:
        return json_response({"detail": "Corrige los errores del paso 1.", "errors": errors}, status=400)

    draft.datos_usuario = user_data
    draft.paso_usuario_completado = True
    draft.paso_actual = max(draft.paso_actual, ProspectoConversionBorrador.Paso.OPERACION)
    draft.save(
        update_fields=[
            "datos_usuario",
            "paso_usuario_completado",
            "paso_actual",
            "updated_at",
        ]
    )
    return json_response(_admin_conversion_detail(draft))


@require_POST
@admin_required
def admin_prospect_conversion_operation_step(request, prospecto_id=None, cliente_id=None, direct_id=None):
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    payload = load_payload(request)
    if payload is None:
        return json_response({"detail": "El cuerpo de la solicitud no es JSON valido."}, status=400)

    if not draft.paso_usuario_completado:
        return json_response({"detail": "Debes completar primero los datos de usuario."}, status=400)

    previous_service_config_id = (draft.datos_operacion or {}).get("serviceConfigId")
    operation_data, service_config, errors = _validate_operation_step(payload)
    if errors:
        return json_response({"detail": "Corrige los errores del paso 2.", "errors": errors}, status=400)

    draft.datos_operacion = operation_data
    draft.paso_operacion_completado = True
    draft.paso_actual = max(draft.paso_actual, ProspectoConversionBorrador.Paso.FICHA_MEDICA)
    if str(previous_service_config_id or "") != str(operation_data["serviceConfigId"]):
        draft.datos_ficha = _blank_medical_data()
        draft.paso_ficha_completado = False
    draft.save(
        update_fields=[
            "datos_operacion",
            "datos_ficha",
            "paso_operacion_completado",
            "paso_ficha_completado",
            "paso_actual",
            "updated_at",
        ]
    )
    return json_response(_admin_conversion_detail(draft))


@require_POST
@admin_required
def admin_prospect_conversion_medical_step(request, prospecto_id=None, cliente_id=None, direct_id=None):
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    if request.content_type and request.content_type.startswith("multipart/form-data"):
        payload_raw = request.POST.get("payload")
        if not payload_raw:
            return json_response({"detail": "Falta el campo 'payload' en el form-data."}, status=400)
        try:
            payload = json.loads(payload_raw)
        except json.JSONDecodeError:
            return json_response({"detail": "El campo 'payload' no es JSON valido."}, status=400)
        
        # Guardamos los documentos (PDF o imagenes) si vienen. El borrador
        # los guarda en filas propias para poder recuperarlos al retomar el
        # wizard.
        uploaded_documents = _uploaded_documents(request)
        error = _validate_document_files(uploaded_documents)
        if error:
            return error
        if uploaded_documents:
            # Los documentos que quedan se reemplazan por los nuevos: sus
            # archivos no se reusan (el storage les pone otro nombre), asi
            # que se borran del almacenamiento para no dejar basura.
            for fila in list(draft.documentos.all()):
                if fila.archivo:
                    fila.archivo.delete(save=False)
            draft.documentos.all().delete()
            for index, uploaded in enumerate(uploaded_documents):
                row = ProspectoConversionBorradorDocumento(borrador=draft, orden=index)
                row.archivo = uploaded
                row.save()
    else:
        payload = load_payload(request)
        if payload is None:
            return json_response({"detail": "El cuerpo de la solicitud no es JSON valido."}, status=400)

    if not draft.paso_operacion_completado:
        return json_response({"detail": "Debes completar primero los datos de la operacion."}, status=400)

    service_config_id = (draft.datos_operacion or {}).get("serviceConfigId")
    service_config = (
        ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico").filter(pk=service_config_id).first()
        if service_config_id
        else None
    )

    medical_data, errors = _validate_medical_step(payload, service_config)
    if errors:
        return json_response({"detail": "Corrige los errores del paso 3.", "errors": errors}, status=400)

    draft.datos_ficha = medical_data
    draft.paso_ficha_completado = True
    draft.paso_actual = max(draft.paso_actual, ProspectoConversionBorrador.Paso.BIOMETRIA)
    draft.save(
        update_fields=[
            "datos_ficha",
            "paso_ficha_completado",
            "paso_actual",
            "updated_at",
        ]
    )
    return json_response(_admin_conversion_detail(draft))


@require_POST
@admin_required
def admin_prospect_conversion_biometric_step(request, prospecto_id=None, cliente_id=None, direct_id=None):
    # Resolve + authorize the draft BEFORE the suspended branch so we
    # preserve the existing "no encontrado / ya procesado / sin permisos"
    # errors even while the flag is on. The suspended path then mutates
    # only the resolved draft and never touches the agent or persistence.
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    if settings.BIOMETRIC_SUSPENDED:
        # Biometric capture is unavailable: advance the wizard without
        # requiring a template. New prospects never had a real template
        # to leak; reactivation drafts keep `datos_biometria` byte-for-byte
        # intact (we only flip the boolean flag so finalize can run).
        kind = "reactivation" if draft.cliente is not None else "new_prospect"
        logger.warning(
            "[SUSPENSION] conversion biometric step bypass kind=%s prospecto_id=%s cliente_id=%s",
            kind,
            getattr(draft.prospecto, "id", None),
            getattr(draft.cliente, "id", None),
        )
        if draft.cliente is not None:
            reactivation_data = dict(draft.datos_biometria or {})
            reactivation_data["template"] = ""
            draft.datos_biometria = reactivation_data
        else:
            draft.datos_biometria = _blank_biometric_data()
        draft.paso_biometria_completado = True
        draft.paso_actual = ProspectoConversionBorrador.Paso.BIOMETRIA
        draft.save(update_fields=[
            "datos_biometria", "paso_biometria_completado", "paso_actual", "updated_at",
        ])
        return json_response(_admin_conversion_detail(draft))

    payload = load_payload(request)
    if payload is None:
        return json_response({"detail": "El cuerpo de la solicitud no es JSON valido."}, status=400)

    if not draft.paso_ficha_completado:
        return json_response({"detail": "Debes completar primero la ficha medica."}, status=400)

    biometric_data, errors = _validate_biometric_step(payload)
    if errors:
        return json_response({"detail": "Corrige los errores del paso 4.", "errors": errors}, status=400)

    draft.datos_biometria = biometric_data
    draft.paso_biometria_completado = True
    draft.paso_actual = ProspectoConversionBorrador.Paso.BIOMETRIA
    draft.save(
        update_fields=[
            "datos_biometria",
            "paso_biometria_completado",
            "paso_actual",
            "updated_at",
        ]
    )
    return json_response(_admin_conversion_detail(draft))


def _rebalance_plan_after_first_payment(operacion, fecha_pago, monto_pago):
    """Rebalance ``operacion``'s plan so the step-5 first payment becomes the
    first cuota in the plan and the remaining saldo is split equally across
    the rest of the cuotas.

    Two paths, both implementing the same rule: "the first payment is the
    cuota that the admin just paid". The remaining ``precioTotal - pago`` is
    redistributed in equal parts (rounded to the cent, remainder on the last
    cuota) over the cuotas that were NOT paid today.

    Path A — ``fecha_pago`` matches an existing cuota's ``fecha_vencimiento``:
        That cuota absorbs the payment (``monto_programado = monto_pago``,
        stays PAGADA after the payment lands). The other cuotas keep their
        ``nro_cuota`` and ``fecha_vencimiento``; only their ``monto_programado``
        is re-scaled so the totals still add up to ``precioTotal``.

    Path B — ``fecha_pago`` does NOT match any existing cuota:
        A new cuota #1 is created with ``fecha_vencimiento = fecha_pago`` and
        ``monto_programado = monto_pago``. The cuotas that came from step 2
        are renumbered 2..N+1 (preserving their original order), and their
        ``monto_programado`` is re-scaled to fit ``precioTotal - monto_pago``
        split evenly among them.

    The helper is intentionally idempotent w.r.t. cuotas that already exist:
    it reads the current rows, decides the new shape, and ``.save()`` each
    row with the new fields. The caller (``_register_first_payment_from_request``)
    is responsible for blocking ``monto_pago > operacion.precio_total`` BEFORE
    calling this helper — that case raises ``_PrimerPagoValidationError`` at
    the view layer.

    Parameters
    ----------
    operacion : ``operations.Operacion``
        Operation whose plan will be rebalanced. Its ``precio_total`` is the
        canonical sum the new plan must match.
    fecha_pago : ``datetime.date``
        Local "today" used as the new cuota's ``fecha_vencimiento`` (Path B)
        or as the lookup key (Path A).
    monto_pago : ``decimal.Decimal``
        Amount paid in step 5. Must be > 0 and <= ``operacion.precio_total``
        (the caller enforces the upper bound).
    """
    precio_total = operacion.precio_total
    saldo_restante = (precio_total - monto_pago).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    # Locked read of the existing plan ordered by insertion order. The plan
    # was just created a few lines above in finalize, so it's already in
    # memory; we still go through the ORM to keep the helper self-contained.
    cuotas_existentes = list(
        operacion.cuotas_plan_pagos.order_by("nro_cuota", "fecha_vencimiento")
    )

    # Path A: fecha_pago matches an existing cuota → reuse that row.
    cuota_reemplazo = next(
        (c for c in cuotas_existentes if c.fecha_vencimiento == fecha_pago),
        None,
    )
    if cuota_reemplazo is not None:
        # The matched cuota keeps its nro_cuota + fecha_vencimiento; only its
        # monto_programado moves to the paid amount.
        cuota_reemplazo.monto_programado = monto_pago
        cuota_reemplazo.save(update_fields=["monto_programado", "updated_at"])

        otras = [c for c in cuotas_existentes if c.id != cuota_reemplazo.id]
        if otras:
            nuevos_montos = split_amount(saldo_restante, len(otras))
            for cuota, nuevo_monto in zip(otras, nuevos_montos):
                cuota.monto_programado = nuevo_monto
                cuota.save(update_fields=["monto_programado", "updated_at"])
        return

    # Path B: no cuota for today → insert a new cuota #1, renumber the rest.
    # We have to renumber because the UniqueConstraint on
    # (operacion, nro_cuota) would reject inserting nro_cuota=1 while the
    # old row #1 still holds it. Two-phase update avoids the constraint
    # blowing up: shift old rows to a safe offset first, then assign the
    # final numbers.
    OFFSET = 10_000

    for index, cuota in enumerate(cuotas_existentes):
        cuota.nro_cuota = OFFSET + index
        cuota.save(update_fields=["nro_cuota", "updated_at"])

    nueva_cuota = CuotaPlanPago.objects.create(
        operacion=operacion,
        nro_cuota=1,
        fecha_vencimiento=fecha_pago,
        monto_programado=monto_pago,
    )

    # Now split saldo_restante across the original cuotas (now renumbered
    # to OFFSET+index) and assign their final nro_cuota = index + 2 so the
    # visible plan reads [1=pagada hoy, 2=primera del paso 2, ...].
    nuevos_montos = split_amount(saldo_restante, len(cuotas_existentes))
    for index, cuota in enumerate(cuotas_existentes):
        cuota.nro_cuota = index + 2
        cuota.monto_programado = nuevos_montos[index]
        cuota.save(update_fields=["nro_cuota", "monto_programado", "updated_at"])


def _register_first_payment_from_request(request, operacion):
    """Create an APROBADO ``PagoRealizado`` for the first quota when the
    admin submits the optional first-payment block during conversion or
    reactivation finalize.

    Reads the multipart fields produced by the wizard step 5:

    * ``primerPagoMetodo`` — ``VIRTUAL`` / ``FISICO`` / ``MIXTO``. Defaults
      to ``VIRTUAL`` when missing (back-compat with the legacy payload
      that only sent ``primerPagoMonto``).
    * ``primerPagoMontoFisico`` / ``primerPagoMontoVirtual`` — breakdown
      amounts. Required for ``MIXTO``; for ``VIRTUAL`` / ``FISICO`` they
      are derived from the single ``primerPagoMonto`` field so the
      wizard can keep sending a flat total when the user does not split
      the payment.
    * ``primerPagoMonto`` — flat total used when the breakdown is
      absent. Kept so older wizard payloads keep working.
    * ``primerPagoComprobante`` — optional receipt file. The model
      ``clean()`` still enforces "VIRTUAL requires receipt" so a missing
      receipt for a virtual payment surfaces a 400 from DRF.
    * ``primerPagoDetalle`` — free-text details.

    Returns the ``PagoRealizado`` when one was created, otherwise
    ``None``. Over-payment is enforced before save via
    ``assert_not_over_payment``; the surrounding view runs inside
    ``transaction.atomic`` so the failure rolls back the whole
    conversion.

    When the admin submits a payment AND a cuotas plan already exists from
    step 2, the helper also calls ``_rebalance_plan_after_first_payment`` so
    the paid cuota reflects the amount that was just paid and the remaining
    saldo is split equally across the other cuotas. See that helper's
    docstring for the exact rule (Path A: fecha matches → reuse; Path B:
    fecha differs → insert new cuota #1 and renumber the rest).
    """
    primer_pago_comprobante = request.FILES.get("primerPagoComprobante")
    primer_pago_monto_raw = (request.POST.get("primerPagoMonto") or "").strip()
    primer_pago_detalle = (request.POST.get("primerPagoDetalle") or "").strip()
    raw_metodo = (request.POST.get("primerPagoMetodo") or "").strip()
    valid_methods = {choice for choice, _ in PagoRealizado.MetodoPago.choices}
    if raw_metodo and raw_metodo not in valid_methods:
        raise _PrimerPagoValidationError(
            {"detail": "El metodo de pago del primer pago no es valido."}
        )
    primer_pago_metodo = raw_metodo or PagoRealizado.MetodoPago.VIRTUAL
    primer_pago_fisico_raw = (request.POST.get("primerPagoMontoFisico") or "").strip()
    primer_pago_virtual_raw = (request.POST.get("primerPagoMontoVirtual") or "").strip()

    # Skip the block entirely when no payment data was supplied. This
    # preserves the legacy behaviour where an empty ``primerPagoMonto``
    # means "no payment yet".
    has_amount_signal = bool(
        primer_pago_monto_raw or primer_pago_fisico_raw or primer_pago_virtual_raw
    )
    if not has_amount_signal and not primer_pago_comprobante:
        return None

    # Snapshot of the pre-existing plan BEFORE any rebalancing. Used to
    # distinguish "the admin already had cuotas from step 2" (rebalance path)
    # from "the fallback just created a single cuota because step 2 was
    # skipped" (legacy path — no rebalance, the existing helper code stays).
    cuotas_previas = list(
        operacion.cuotas_plan_pagos.order_by("nro_cuota", "fecha_vencimiento")
    )

    primera_cuota = cuotas_previas[0] if cuotas_previas else None
    if primera_cuota is None:
        return None

    # Legacy back-compat: if the wizard sent only a receipt (no amount),
    # default the total to the cuota base, mirroring the pre-PR-4 path.
    if not has_amount_signal and primer_pago_comprobante:
        primer_pago_monto_raw = str(primera_cuota.monto_programado)

    def _parse_decimal(raw_value, field_name):
        if not raw_value:
            return Decimal("0")
        try:
            return Decimal(raw_value)
        except (InvalidOperation, ValueError):
            raise _PrimerPagoValidationError(
                {"detail": f"El monto {field_name} del primer pago no es valido."}
            )

    if primer_pago_metodo == PagoRealizado.MetodoPago.MIXTO:
        monto_fisico = _parse_decimal(primer_pago_fisico_raw, "fisico")
        monto_virtual = _parse_decimal(primer_pago_virtual_raw, "virtual")
        monto_pagado = monto_fisico + monto_virtual
        if not primer_pago_monto_raw:
            primer_pago_monto_raw = str(monto_pagado)
        else:
            try:
                monto_pagado = Decimal(primer_pago_monto_raw)
            except (InvalidOperation, ValueError):
                raise _PrimerPagoValidationError(
                    {"detail": "El monto del primer pago no es valido."}
                )
    elif primer_pago_metodo == PagoRealizado.MetodoPago.FISICO:
        if primer_pago_fisico_raw:
            monto_fisico = _parse_decimal(primer_pago_fisico_raw, "fisico")
            monto_pagado = monto_fisico
        else:
            monto_fisico = _parse_decimal(primer_pago_monto_raw, "total")
            monto_pagado = monto_fisico
        monto_virtual = Decimal("0")
    else:  # VIRTUAL (default)
        if primer_pago_virtual_raw:
            monto_virtual = _parse_decimal(primer_pago_virtual_raw, "virtual")
            monto_pagado = monto_virtual
        else:
            monto_virtual = _parse_decimal(primer_pago_monto_raw, "total")
            monto_pagado = monto_virtual
        monto_fisico = Decimal("0")

    # Last-chance normalisation: when no breakdown was sent and the flat
    # total was empty, ``monto_pagado`` is still 0 — treat that as "no
    # payment" and exit silently.
    if monto_pagado <= 0:
        return None

    # Hard cap: the first payment can never exceed the operation's price
    # total. The rebalance helper assumes ``monto_pago <= precio_total`` so
    # the saldo_restante stays non-negative; reject anything larger with a
    # 400 instead of silently producing negative cuotas.
    if monto_pagado > operacion.precio_total:
        raise _PrimerPagoValidationError(
            {"detail": "El pago no puede superar el precio total del tratamiento."}
        )

    # Rebalance the plan so the paid cuota reflects the amount that was
    # just paid. Only applies when step 2 produced more than one cuota
    # (i.e. there is an actual plan to redistribute). The fallback path
    # (single auto-created cuota) keeps the legacy behaviour: the cuota's
    # ``monto_programado`` was already set to ``first_payment_amount`` by
    # the caller in ``admin_prospect_conversion_finalize``.
    if len(cuotas_previas) >= 2:
        _rebalance_plan_after_first_payment(
            operacion,
            fecha_pago=timezone.localdate(),
            monto_pago=monto_pagado,
        )

    # Re-fetch the cuota that should hold this payment AFTER the rebalance.
    # Path A keeps ``nro_cuota`` of the matched cuota; Path B inserts a new
    # ``nro_cuota=1``. Either way the first cuota after rebalance is the
    # one the payment lands against.
    cuota_destino = operacion.cuotas_plan_pagos.order_by(
        "nro_cuota", "fecha_vencimiento"
    ).first()

    assert_not_over_payment(cuota_destino, monto_pagado)

    pago = PagoRealizado(
        cuota=cuota_destino,
        monto_pagado=monto_pagado,
        metodo_pago=primer_pago_metodo,
        monto_fisico=monto_fisico,
        monto_virtual=monto_virtual,
        comprobante_url=primer_pago_comprobante,
        detalles_pago=primer_pago_detalle
        or "Comprobante de primer pago registrado durante la conversion.",
        estado_verificacion=PagoRealizado.EstadoVerificacion.APROBADO,
        verificado_por=request.user,
        fecha_verificacion=timezone.now(),
        observacion_verificacion="Pago confirmado durante la conversion.",
    )
    pago.full_clean()
    pago.save()
    return pago


class _PrimerPagoValidationError(Exception):
    """Internal sentinel raised by ``_register_first_payment_from_request``.

    The view catches this exception and returns a 400 with the carried
    error payload. Using a sentinel (rather than letting
    ``PagoRealizado.full_clean`` raise ``ValidationError`` directly)
    keeps the helper return value simple — every other error path
    already bubbles up via DRF or Django.
    """

    def __init__(self, payload):
        super().__init__(payload.get("detail", ""))
        self.payload = payload


@require_POST
@admin_required
@transaction.atomic
def admin_prospect_conversion_finalize(request, prospecto_id=None, cliente_id=None, direct_id=None):
    draft, error = _get_draft_convertible(
        request, prospecto_id=prospecto_id, cliente_id=cliente_id, direct_id=direct_id
    )
    if error:
        return json_response({"detail": error}, status=400)

    document_files, document_error = _get_document_files(request, draft=draft)
    if document_error:
        return document_error

    if not (
        draft.paso_usuario_completado
        and draft.paso_operacion_completado
        and draft.paso_ficha_completado
        and draft.paso_biometria_completado
    ):
        return json_response({"detail": "Debes completar los cuatro pasos antes de finalizar."}, status=400)

    user_data = draft.datos_usuario or {}
    operation_data = draft.datos_operacion or {}
    medical_data = draft.datos_ficha or {}
    biometric_data = draft.datos_biometria or {}
    analisis_data = medical_data.get("analisisEstetico") or {}

    # Direct-mode ``origen`` validation — the field is collected on
    # step 1's required radio and travels through ``datos_usuario``.
    # Validate up front so a stale draft carrying an unknown value
    # fails fast with a clear 400 instead of crashing the model
    # ``full_clean`` later in the flow. The default ``NUEVO`` covers
    # drafts that omit the key entirely (mirrors the spec's
    # "Omitting origen in the payload defaults it to NUEVO"
    # scenario). Prospect and reactivation branches never carry
    # ``origen`` here, so the check is effectively direct-only.
    raw_origen = user_data.get("origen")
    if draft.prospecto is None and draft.cliente is None:
        if raw_origen is not None and raw_origen not in dict(Cliente.Origen.choices):
            return json_response(
                {"detail": "El origen del cliente no es valido."},
                status=400,
            )

    service_config = (
        ServicioConfig.objects.select_related("tipo_servicio", "proc_estetico")
        .filter(pk=operation_data.get("serviceConfigId"), activo=True)
        .first()
    )
    if not service_config:
        return json_response({"detail": "El servicio seleccionado ya no esta disponible."}, status=400)

    client_role = Rol.objects.filter(rol="CLIENTE").first()
    if not client_role:
        return json_response({"detail": "No existe el rol CLIENTE configurado en el sistema."}, status=500)

    if draft.prospecto:
        # Nueva cuenta para prospecto
        if not user_data.get("passwordHash"):
            return json_response({"detail": "El borrador no tiene una contraseña valida para crear la cuenta."}, status=400)

        username = user_data.get("username", "")
        if Usuario.objects.filter(username=username).exists():
            return json_response({"detail": "Ya existe una cuenta con el usuario seleccionado. Actualiza el paso 1 antes de continuar."}, status=400)

        user = Usuario.objects.create(
            username=username,
            email=user_data.get("email", ""),
            primer_nombre=user_data["primerNombre"],
            segundo_nombre=user_data.get("segundoNombre", ""),
            apellido_paterno=user_data["apellidoPaterno"],
            apellido_materno=user_data.get("apellidoMaterno", ""),
            rol=client_role,
            is_active=True,
            is_staff=False,
            is_superuser=False,
            password=user_data["passwordHash"],
        )

        target_branch = draft.prospecto.sucursal_registro or _get_branch_for_scope_check(request)
        if not target_branch:
            return json_response({"detail": "No encontramos una sucursal activa para completar la conversión."}, status=400)

        # Keep Usuario.sucursal in sync with Cliente.sucursal_origen at
        # creation time. Subsequent branch moves (migrar) only touch
        # Usuario.sucursal; sucursal_origen stays immutable.
        user.sucursal = target_branch
        user.save(update_fields=["sucursal", "updated_at"])

        cliente = Cliente.objects.create(
            usuario=user,
            sucursal_origen=target_branch,
            ci=user_data.get("ci", ""),
            fecha_nacimiento=date.fromisoformat(user_data["fechaNacimiento"]),
            nro_hijos=int(user_data.get("nroHijos") or 0),
            direccion_domicilio=user_data.get("direccionDomicilio", ""),
            telefono=user_data.get("telefono", ""),
            ocupacion=user_data.get("ocupacion", ""),
            observaciones=user_data.get("observacionesCliente", ""),
            # ``origen`` is collected by the prospect-create page's
            # required radio and threaded onto ``Prospecto.origen`` at
            # creation time. Finalize MUST copy the source prospect's
            # tag verbatim — the prospect branch is metadata-driven,
            # so the draft's step-1 field (which only exists in
            # ``mode='direct'``) is irrelevant here. ``default="NUEVO"``
            # on the model keeps legacy prospects backfilled by
            # migration 0016 on the safe side.
            origen=draft.prospecto.origen,
        )
    elif draft.cliente:
        # Actualizacion de cliente existente (reactivacion).
        #
        # Live profile updates during reactivation must go through
        # ``PATCH /api/admin/clientes/<id>/perfil/``. This wizard only
        # persists clinical annotations for the new procedure
        # (``observacionesCliente``); identity/contact fields stay on
        # the live ``Usuario``/``Cliente`` rows untouched so a stray
        # edit in step 1 of an in-flight draft cannot silently
        # rewrite the live identity on finalize.
        #
        # ``origen`` is also write-once: the reactivation branch MUST
        # NOT overwrite the live value even if the draft happens to
        # carry a different one — that mirrors the write-once contract
        # the perfil endpoint already enforces and prevents a stale
        # draft from silently re-tagging a returning patient.
        cliente = draft.cliente
        if user_data.get("observacionesCliente") is not None:
            cliente.observaciones = user_data.get("observacionesCliente") or ""
            cliente.save(update_fields=["observaciones", "updated_at"])
    else:
        # Creacion directa de cliente (sin prospecto, sin cliente previo).
        # Reuses the prospect branch's user+cliente creation flow but skips
        # `marcar_como_convertido()` and prospect-biometric migration, which
        # both are impossible because no prospect FK is set on the draft.
        # The biometric stamping block below takes the reactivation path
        # (no prospect to migrate from) and stamps any template captured
        # during step 4 directly onto the freshly-created Cliente.
        if not user_data.get("passwordHash"):
            return json_response({"detail": "El borrador no tiene una contraseña valida para crear la cuenta."}, status=400)

        username = user_data.get("username", "")
        if Usuario.objects.filter(username=username).exists():
            return json_response({"detail": "Ya existe una cuenta con el usuario seleccionado. Actualiza el paso 1 antes de continuar."}, status=400)

        user = Usuario.objects.create(
            username=username,
            email=user_data.get("email", ""),
            primer_nombre=user_data["primerNombre"],
            segundo_nombre=user_data.get("segundoNombre", ""),
            apellido_paterno=user_data["apellidoPaterno"],
            apellido_materno=user_data.get("apellidoMaterno", ""),
            rol=client_role,
            is_active=True,
            is_staff=False,
            is_superuser=False,
            password=user_data["passwordHash"],
        )

        # No `draft.prospecto.sucursal_registro` to fall back on. Direct mode
        # is admin-driven and uses the admin's effective branch: scope branch
        # for branch admins, session/principal branch for principal admins
        # (matching the same fallback that ``get_user_branch`` uses for
        # principal admins in other admin endpoints). Only if every fallback
        # is empty do we surface the "no branch" error.
        target_branch = _get_branch_for_scope_check(request) or get_user_branch(request)
        if not target_branch:
            return json_response({"detail": "No encontramos una sucursal activa para completar la conversión."}, status=400)

        # Keep Usuario.sucursal in sync with Cliente.sucursal_origen at
        # creation time (same invariant as the prospect branch).
        user.sucursal = target_branch
        user.save(update_fields=["sucursal", "updated_at"])

        cliente = Cliente.objects.create(
            usuario=user,
            sucursal_origen=target_branch,
            ci=user_data.get("ci", ""),
            fecha_nacimiento=date.fromisoformat(user_data["fechaNacimiento"]),
            nro_hijos=int(user_data.get("nroHijos") or 0),
            direccion_domicilio=user_data.get("direccionDomicilio", ""),
            telefono=user_data.get("telefono", ""),
            ocupacion=user_data.get("ocupacion", ""),
            observaciones=user_data.get("observacionesCliente", ""),
            # ``origen`` is collected by the direct-mode wizard's step 1
            # radio and threaded through ``datos_usuario``. Invalid
            # values are caught by ``Cliente.full_clean`` and surface as
            # a 400 — matches the spec's "Unknown origin value rejected
            # on creation" scenario. When the draft omits the key the
            # model default of ``NUEVO`` applies.
            origen=user_data.get("origen") or Cliente.Origen.NUEVO,
        )

    # If the prospect enrollment endpoint already captured the fingerprint
    # during the wizard (step 4 now triggers a real capture), the row
    # currently sits on the prospecto FK. Re-attach it to the freshly
    # created cliente (and its BiometricAttempt rows) atomically before
    # the rest of finalize runs. We update in-place rather than
    # delete+insert so the encrypted template survives the transition.
    if draft.prospecto is not None:
        # New prospect finalize: under suspension skip BOTH the prospect→cliente
        # Huella/Attempt migration AND the legacy "stamp a row from the
        # wizard payload" fallback so prospect-owned history and rows stay
        # byte-for-byte unchanged. The conversion still produces the user,
        # operation, and medical records.
        if not settings.BIOMETRIC_SUSPENDED:
            migrated = HuellaBiometricaCliente.objects.filter(
                prospecto=draft.prospecto, cliente__isnull=True
            ).update(cliente=cliente, prospecto=None)
            BiometricAttempt.objects.filter(
                prospecto=draft.prospecto, cliente__isnull=True
            ).update(cliente=cliente, prospecto=None)
            # Legacy drafts (saved before this PR landed) carried a
            # `pending-enrollment` sentinel template and never hit the new
            # prospect endpoint. If no real row was migrated, fall back to
            # stamping one from the wizard payload so finalize still
            # produces a huella + attempt row.
            if migrated == 0 and biometric_data.get("template"):
                # Coerce string → bytes (BinaryField can't accept str).
                raw_template = biometric_data.get("template", "") or b""
                template_bytes = (
                    raw_template
                    if isinstance(raw_template, (bytes, bytearray, memoryview))
                    else raw_template.encode("utf-8")
                )
                HuellaBiometricaCliente.objects.update_or_create(
                    cliente=cliente,
                    defaults={
                        "proveedor": biometric_data.get("provider") or HuellaBiometricaCliente.Proveedor.MOCK_LEGACY,
                        "template_biometrico": template_bytes,
                        "device_serial": biometric_data.get("deviceSerial", ""),
                        "calidad_captura": int(biometric_data.get("quality") or 0),
                        "consentimiento_aceptado": bool(biometric_data.get("consentAccepted")),
                        "registrado_por": request.user,
                    }
                )
    else:
        # Reactivation path: there is no prospecto to migrate from. Fall
        # back to the legacy "stamp a row from the wizard payload" path
        # so older drafts keep working.
        if settings.BIOMETRIC_SUSPENDED:
            # Keep existing HuellaBiometricaCliente rows byte-for-byte unchanged; finalize
            # still produces the user/operation/medical records without touching the
            # historical template or attempts log.
            pass
        else:
            # ``datos_biometria`` is a JSONField; the template may arrive as
            # either ``str`` (legacy MOCK payload) or ``bytes`` (real DP
            # capture). The ``HuellaBiometricaCliente.template_biometrico``
            # column is a BinaryField, so encode the payload before insert/
            # update — otherwise SQLite (and strict PG bytea drivers) reject
            # a string with "memoryview: a bytes-like object is required".
            raw_template = biometric_data.get("template", "") or b""
            template_bytes = (
                raw_template
                if isinstance(raw_template, (bytes, bytearray, memoryview))
                else raw_template.encode("utf-8")
            )
            HuellaBiometricaCliente.objects.update_or_create(
                cliente=cliente,
                defaults={
                    "proveedor": biometric_data.get("provider") or HuellaBiometricaCliente.Proveedor.MOCK_LEGACY,
                    "template_biometrico": template_bytes,
                    "device_serial": biometric_data.get("deviceSerial", ""),
                    "calidad_captura": int(biometric_data.get("quality") or 0),
                    "consentimiento_aceptado": bool(biometric_data.get("consentAccepted")),
                    "registrado_por": request.user,
                }
            )

    # Phase 2A5: propagate the wizard-minted UUID from
    # ``datos_biometria["externalId"]`` onto BOTH ``Usuario.biometric_external_id``
    # AND ``Cliente.external_id``. The pre_save signal normally auto-mints a
    # UUID on Usuario INSERT, but the frontend mints an independent UUID
    # at capture time and persists it through the wizard; finalize MUST
    # prefer that wizard-minted value so DP4500's enroll and the cita
    # verify endpoints agree on the cross-system handle. The whole block
    # runs inside the @transaction.atomic decorator on this view, so a
    # failure in either save rolls back the user + cliente + huella
    # writes above.
    external_id_raw = (biometric_data.get("externalId") or "").strip()
    if external_id_raw:
        from uuid import UUID as _UUID
        try:
            wizard_external_id = _UUID(external_id_raw)
        except (ValueError, AttributeError):
            # Malformed UUID — leave the signal's value untouched; the
            # upstream capture flow is responsible for producing a
            # well-formed v4 UUID.
            wizard_external_id = None
        if wizard_external_id is not None:
            # Override the Usuario row's UUID so it matches the wizard's
            # mint. ``save(update_fields=...)`` is intentional: the
            # wizard's value is the cross-system source of truth and we
            # do not want to disturb any other column on Usuario during
            # finalize.
            user.biometric_external_id = wizard_external_id
            user.save(update_fields=["biometric_external_id", "updated_at"])
            # Mirror on Cliente so ``CitaBiometricVerifyView`` can resolve
            # the user from the cita path directly (operacion.paciente).
            # The field was added in customers migration 0018; using
            # ``update_fields`` keeps the save focused.
            cliente.external_id = wizard_external_id
            cliente.save(update_fields=["external_id", "updated_at"])

    analisis = AnalisisEstetico.objects.create(
        paciente=cliente,
        fecha_analisis=date.fromisoformat(medical_data["fechaFicha"]) if medical_data.get("fechaFicha") else timezone.localdate(),
        tipo_piel_id=int(analisis_data["tipoPielId"]),
        grado_deshidratacion_id=int(analisis_data["gradoDeshidratacionId"]),
        grosor_piel_id=int(analisis_data["grosorPielId"]),
        observaciones=medical_data.get("observaciones", ""),
        alergias_productos_texto=analisis_data.get("alergiasProductos") or [],
    )
    for patologia_id in analisis_data.get("patologiaIds") or []:
        PatologiaPorAnalisis.objects.create(
            analisis=analisis,
            patologia_id=patologia_id,
        )

    # `cuotasTotales` y `sesionesTotales` pueden venir `None` si el admin
    # no las definio en el paso 2; el modelo `Operacion` exige un entero
    # positivo, asi que usamos el default (1) en ese caso. Solo creamos
    # `CuotaPlanPago` para las fechas que el admin haya enviado; las demas
    # se configuraran despues.
    raw_cuotas_totales = operation_data.get("cuotasTotales")
    if raw_cuotas_totales in (None, ""):
        cuotas_totales_value = 1
        due_dates_to_create = []
    else:
        cuotas_totales_value = int(raw_cuotas_totales)
        due_dates_to_create = operation_data.get("fechasVencimientoCuotas") or []

    raw_sesiones_totales = operation_data.get("sesionesTotales")
    if raw_sesiones_totales in (None, ""):
        sesiones_totales_value = 1
    else:
        sesiones_totales_value = int(raw_sesiones_totales)

    operacion = Operacion.objects.create(
        paciente=cliente,
        servicio_config=service_config,
        zona_general=operation_data.get("zonaGeneral", ""),
        zona_especifica=operation_data.get("zonaEspecifica", ""),
        precio_total=Decimal(operation_data["precioTotal"]),
        cuotas_totales=cuotas_totales_value,
        sesiones_totales=sesiones_totales_value,
        fecha_inicio=date.fromisoformat(operation_data["fechaInicio"]) if operation_data.get("fechaInicio") else None,
        fecha_final=date.fromisoformat(operation_data["fechaFinal"]) if operation_data.get("fechaFinal") else None,
        estado=operation_data.get("estado") or Operacion.Estado.EN_PROCESO,
        detalles_op=operation_data.get("detallesOperacion", ""),
        recomendaciones=operation_data.get("recomendaciones", ""),
    )

    if due_dates_to_create:
        quota_amounts = split_amount(Decimal(operation_data["precioTotal"]), cuotas_totales_value)
        for cuota_index, fecha_vencimiento in enumerate(due_dates_to_create):
            CuotaPlanPago.objects.create(
                operacion=operacion,
                nro_cuota=cuota_index + 1,
                fecha_vencimiento=date.fromisoformat(fecha_vencimiento),
                monto_programado=quota_amounts[cuota_index] if cuota_index < len(quota_amounts) else Decimal("0.00"),
            )
    # Fallback: when the admin didn't define cuotasTotales in step 2 but
    # registers a first payment in step 5, the operation still needs at
    # least one ``CuotaPlanPago`` for the payment to land against. Without
    # this row ``_register_first_payment_from_request`` would skip silently
    # (no cuota → no row) and the operation would render as "0 cuota(s)"
    # in /cms/operaciones/<id>. The rebalance helper
    # ``_rebalance_plan_after_first_payment`` only runs when the plan has
    # >= 2 cuotas, so this single-cuota fallback keeps the legacy
    # behaviour: ``monto_programado`` is set to the amount the admin just
    # paid (not the full precio_total), the cuota resolves to PAGADO as
    # soon as the payment lands, and any residual saldo can be split into
    # additional cuotas from /cms/operaciones/<id>.
    first_payment_signal = any(
        [
            (request.POST.get("primerPagoMonto") or "").strip(),
            (request.POST.get("primerPagoMontoFisico") or "").strip(),
            (request.POST.get("primerPagoMontoVirtual") or "").strip(),
            request.FILES.get("primerPagoComprobante"),
        ]
    )
    if not due_dates_to_create and first_payment_signal:
        def _parse_amount(raw):
            if not raw:
                return Decimal("0")
            try:
                return Decimal(raw)
            except (InvalidOperation, ValueError):
                return Decimal("0")

        # The cuota's monto_programado equals the amount the admin just
        # paid, so the cuota resolves to PAGADO as soon as the payment is
        # recorded. If the admin wants to distribute the residual into
        # additional cuotas they can do so from /cms/operaciones/<id>.
        first_payment_amount = (
            _parse_amount(request.POST.get("primerPagoMontoFisico"))
            + _parse_amount(request.POST.get("primerPagoMontoVirtual"))
        ) or _parse_amount(request.POST.get("primerPagoMonto"))
        if first_payment_amount > Decimal("0"):
            CuotaPlanPago.objects.create(
                operacion=operacion,
                nro_cuota=1,
                fecha_vencimiento=timezone.localdate(),
                monto_programado=first_payment_amount,
            )
    # Optional first-payment block. Helper returns ``None`` when no
    # payment data was supplied and creates an APROBADO row otherwise.
    # Comprobante is now optional — ``PagoRealizado.clean`` rejects
    # VIRTUAL without receipt, and ``assert_not_over_payment`` rejects
    # amounts that would exceed the cuota.
    try:
        _register_first_payment_from_request(request, operacion)
    except _PrimerPagoValidationError as exc:
        return json_response(exc.payload, status=400)
    except DjangoValidationError as exc:
        # ``PagoRealizado.full_clean`` raised — surface the message via 400.
        message = exc.messages[0] if getattr(exc, "messages", None) else str(exc)
        if isinstance(message, dict):
            message = message.get("detail") or next(iter(message.values()), str(exc))
        return json_response({"detail": str(message)}, status=400)
    except DRFValidationError as exc:
        detail = getattr(exc, "detail", None)
        if isinstance(detail, dict):
            detail = detail.get("detail") or next(iter(detail.values()), str(exc))
        return json_response({"detail": str(detail)}, status=400)

    ficha = FichaClinica.objects.create(
        operacion=operacion,
        fecha_ficha=date.fromisoformat(medical_data["fechaFicha"]) if medical_data.get("fechaFicha") else timezone.localdate(),
        motivo_consulta=medical_data.get("motivoConsulta", ""),
        observaciones=medical_data.get("observaciones", ""),
        firma_paciente_ci=medical_data.get("firmaPacienteCi") or user_data.get("ci", ""),
        consentimiento_aceptado=bool(medical_data.get("consentimientoAceptado")),
    )

    # Cada documento adjunto es una fila propia de la ficha.
    _adjuntar_documentos_a_ficha(ficha, document_files)

    # Los documentos que quedaron en el borrador ya no sirven: la ficha ya
    # tiene los suyos. Se borran del almacenamiento para no dejar archivos
    # huerfanos en el bucket (el borrador desaparece al final del cierre).
    _limpiar_documentos_del_borrador(draft)

    for antecedente in medical_data.get("antecedentes", []):
        FichaAntecedenteMedico.objects.create(
            ficha=ficha,
            antecedente_id=antecedente["antecedenteId"],
            tipo_antecedente=antecedente["tipoAntecedente"],
            detalle=antecedente.get("detalle", ""),
        )

    for implante in medical_data.get("implantes", []):
        FichaImplanteInjerto.objects.create(
            ficha=ficha,
            implante_id=implante["implanteId"],
            detalle=implante.get("detalle", ""),
        )

    for cirugia in medical_data.get("cirugias", []):
        FichaCirugiaEstetica.objects.create(
            ficha=ficha,
            cirugia_id=cirugia["cirugiaId"],
            hace_cuanto_tiempo=cirugia.get("haceCuantoTiempo", ""),
            detalle=cirugia.get("detalle", ""),
        )

    for field_id, response_data in (medical_data.get("fieldResponses") or {}).items():
        respuesta = FichaRespuestaCampo.objects.create(
            ficha=ficha,
            campo_id=int(field_id),
            valor_texto=response_data.get("valueText", ""),
            valor_numero=Decimal(response_data["valueNumber"]) if response_data.get("valueNumber") else None,
            valor_fecha=date.fromisoformat(response_data["valueDate"]) if response_data.get("valueDate") else None,
            valor_booleano=response_data.get("valueBoolean"),
            detalle=response_data.get("detail", ""),
        )
        for option_id in response_data.get("optionIds", []):
            FichaRespuestaOpcion.objects.create(
                respuesta=respuesta,
                opcion_id=option_id,
            )

    is_reactivation = draft.cliente is not None
    is_direct_create = draft.prospecto is None and draft.cliente is None
    if draft.prospecto:
        draft.prospecto.marcar_como_convertido(cliente, save=True)
    elif is_reactivation:
        # La reactivacion debe dejar al cliente habilitado para nuevos procedimientos.
        cliente.cambiar_estado(Cliente.Estado.ACTIVO, save=True, manual=True)

    draft.delete()

    if is_direct_create:
        detail_message = "El cliente fue creado correctamente."
    elif is_reactivation:
        detail_message = "El proceso finalizo correctamente."
    else:
        detail_message = "El prospecto fue convertido correctamente a cliente."

    return json_response(
        {
            "detail": detail_message,
            "client": {
                "id": cliente.id,
                "name": cliente.usuario.nombre_completo,
                "clienteCodigo": cliente.cliente_codigo,
            },
            "operation": {
                "id": operacion.id,
                "procedure": service_config.proc_estetico.proceso if service_config.proc_estetico else service_config.tipo_servicio.tipo,
            },
        },
        status=201,
    )
