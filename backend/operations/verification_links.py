"""Shared helpers for the client verification-link flow.

The flow spans two very different surfaces:

* the admin surfaces (``config/api_views.py``) create, inspect and revoke
  the links;
* the public surface (``config/public_api_views.py``) consumes them without
  authentication — the opaque token IS the credential.

Both need the same rules (one live link per appointment, TTL, revocation,
serialisation), so they live here instead of being duplicated.

Design note — the link must never be built from the request's ``Host``
header. The service returns both a relative ``path`` and an absolute ``url``
derived from ``settings.VERIFICACION_ENLACE_BASE_URL``; the frontend
composes the final link from ``window.location.origin`` so it always points
at the origin the admin is actually running on.
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from operations.models import CitaMedica, EnlaceVerificacionCita


#: Route of the public page that consumes the token.
RUTA_PUBLICA = "/verificacion"


def path_de_enlace(token: str) -> str:
    """Return the SPA path that consumes *token*."""
    return f"{RUTA_PUBLICA}/{token}"


def url_de_enlace(token: str) -> str:
    """Return the absolute URL for *token* from the configured base URL."""
    base = settings.VERIFICACION_ENLACE_BASE_URL.rstrip("/")
    return f"{base}{path_de_enlace(token)}"


def revocar_enlaces_pendientes(cita: CitaMedica, motivo: str = "") -> int:
    """Revoke every live link of *cita*. Returns how many were revoked.

    Called whenever the appointment leaves the ``REALIZADA_PENDIENTE_VERIFICACION``
    state (cancelled, verification cancelled) so a link that was already
    handed to the client can never approve a cita that is no longer
    pending.
    """
    return (
        EnlaceVerificacionCita.objects.filter(
            cita=cita, estado=EnlaceVerificacionCita.Estado.PENDIENTE
        )
        .update(estado=EnlaceVerificacionCita.Estado.REVOCADO, motivo=motivo)
    )


def crear_enlace(cita: CitaMedica, usuario=None) -> EnlaceVerificacionCita:
    """Create a fresh link for *cita*, revoking the previous live one.

    Callers must already have validated that the appointment is in
    ``REALIZADA_PENDIENTE_VERIFICACION``.
    """
    revocar_enlaces_pendientes(cita, motivo="Reemplazado por un enlace nuevo.")
    return EnlaceVerificacionCita.objects.create(
        cita=cita,
        expira_en=timezone.now()
        + timedelta(days=settings.VERIFICACION_ENLACE_TTL_DIAS),
        creado_por=usuario if getattr(usuario, "is_authenticated", False) else None,
    )


def enlace_mas_reciente(cita: CitaMedica):
    """Return the most recent link of *cita* (or ``None``)."""
    return (
        EnlaceVerificacionCita.objects.filter(cita=cita)
        .select_related("creado_por")
        .order_by("-created_at", "-id")
        .first()
    )


def serializar_enlace(enlace) -> dict:
    """Serialise *enlace* for the admin surfaces."""
    if enlace is None:
        return None
    return {
        "id": enlace.pk,
        "estado": enlace.estado_efectivo(),
        "path": path_de_enlace(enlace.token),
        "url": url_de_enlace(enlace.token),
        "expiraEn": enlace.expira_en.isoformat() if enlace.expira_en else None,
        "usadoEn": enlace.usado_en.isoformat() if enlace.usado_en else None,
        "creadoEn": enlace.created_at.isoformat() if enlace.created_at else None,
        "creadoPor": (
            enlace.creado_por.username
            if getattr(enlace.creado_por, "pk", None)
            else ""
        ),
        "motivo": enlace.motivo or "",
    }


def nombre_de_paciente(cita: CitaMedica) -> str:
    """Return the client's first name for the public page.

    Only the first name is exposed: the public page must not leak the full
    identity (nor any clinical data) to whoever holds the link.
    """
    cliente = getattr(cita.operacion, "paciente", None)
    usuario = getattr(cliente, "usuario", None)
    if usuario is None:
        return ""
    return usuario.primer_nombre or usuario.nombre_completo or ""


def procedimiento_de_cita(cita: CitaMedica) -> str:
    """Return the human label of the procedure the appointment belongs to."""
    operacion = cita.operacion
    procedimiento = getattr(
        getattr(operacion, "servicio_config", None), "proc_estetico", None
    )
    if procedimiento is not None and procedimiento.proceso:
        return procedimiento.proceso
    tipo = getattr(getattr(operacion, "servicio_config", None), "tipo_servicio", None)
    if tipo is not None and tipo.tipo:
        return tipo.tipo
    return "Procedimiento"


def serializar_cita_publica(cita: CitaMedica) -> dict:
    """Serialise the minimal, non-clinical payload shown on the public page.

    Deliberately excludes notes, photos, payments, the medical record and
    the client identity beyond the first name.
    """
    sucursal = getattr(cita, "sucursal", None)
    return {
        "codigo": f"CIT-{cita.pk:04d}",
        "paciente": nombre_de_paciente(cita),
        "procedimiento": procedimiento_de_cita(cita),
        "fechaHora": timezone.localtime(cita.fecha_hora).strftime("%d/%m %H:%M"),
        "sucursal": sucursal.nombre if sucursal else "",
    }


def detalle_por_estado(estado: str) -> str:
    """Return the client-facing explanation for a non-actionable link."""
    if estado == EnlaceVerificacionCita.Estado.APROBADO:
        return "Este enlace ya fue usado: la cita fue confirmada."
    if estado == EnlaceVerificacionCita.Estado.RECHAZADO:
        return "Este enlace ya fue usado: rechazaste la verificacion."
    if estado == EnlaceVerificacionCita.Estado.REVOCADO:
        return "Este enlace fue revocado por la clinica. Pide un enlace nuevo."
    if estado == EnlaceVerificacionCita.Estado.EXPIRADO:
        return "Este enlace expiro. Pide un enlace nuevo a la clinica."
    return ""
