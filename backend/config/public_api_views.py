"""Public endpoints for the client verification link.

These endpoints are **unauthenticated on purpose**: the opaque token in the
URL IS the credential (decision taken by the owner — see
``openspec/changes/verificacion-cliente-por-enlace/proposal.md``). The
mitigations are: single use, expiry, revocation when a new link is generated
and revocation when the appointment leaves the pending state.

The payload exposed here is deliberately minimal (client first name,
appointment date/time, procedure, branch). No notes, no photos, no payments,
no medical record.
"""

from django.db import transaction
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from config.api_helpers import json_response
from operations.models import CitaMedica, EnlaceVerificacionCita, EventoConfirmacionCita
from operations.verification_links import (
    detalle_por_estado,
    serializar_cita_publica,
)


#: Link states in which the link was already used by the client: the public
#: page answers ``404``, indistinguishable from a token that never existed.
#: A used link leads nowhere.
#:
#: ``REVOCADO`` and ``EXPIRADO`` are NOT in this tuple on purpose: those
#: links are not used, they are void, and the client still has to ask the
#: clinic for a new one — so the page explains what happened instead of
#: pretending the link never existed.
ESTADOS_ENLACE_USADO = (
    EnlaceVerificacionCita.Estado.APROBADO,
    EnlaceVerificacionCita.Estado.RECHAZADO,
)


def _request_ip(request):
    forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _enlace_bloqueado(token):
    """Return the link row for *token*, or ``None`` when it does not exist.

    The row is locked ``FOR UPDATE`` so two tabs racing on the same link
    cannot both decide: the second one sees the terminal state written by
    the first and is refused with ``409``.
    """
    return (
        EnlaceVerificacionCita.objects.select_for_update(of=("self",))
        .select_related("cita__operacion__paciente__usuario", "cita__sucursal")
        .filter(token=token)
        .first()
    )


def _cita_bloqueada(cita_id):
    return (
        CitaMedica.objects.select_for_update(of=("self",))
        .select_related(
            "operacion__paciente__usuario",
            "operacion__servicio_config__tipo_servicio",
            "operacion__servicio_config__proc_estetico",
            "sucursal",
        )
        .filter(pk=cita_id)
        .first()
    )


@require_GET
@transaction.atomic
def public_verification_link(request, token):
    """GET /api/public/verificacion/<token>/

    Returns the state of the link and the minimal appointment payload. A
    known-but-unusable link still answers ``200`` so the page can explain
    what happened; only an unknown token answers ``404``.

    A link the client already used (``APROBADO`` / ``RECHAZADO``) is the
    exception: it answers ``404`` with the very same body as an unknown
    token, because a used link leads nowhere.
    """
    enlace = _enlace_bloqueado(token)
    if not enlace:
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )

    # A stale PENDIENTE link is reported as EXPIRADO (derived, not stored)
    # so the page explains the truth instead of offering a dead action.
    estado = enlace.estado_efectivo()

    if estado in ESTADOS_ENLACE_USADO:
        # The client already decided with this link: it is spent. Answer the
        # same 404 as an unknown token so the URL stops leading anywhere.
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )

    payload = {
        "estado": estado,
        "expiraEn": enlace.expira_en.isoformat() if enlace.expira_en else None,
        "cita": serializar_cita_publica(enlace.cita),
    }
    if estado != EnlaceVerificacionCita.Estado.PENDIENTE:
        payload["detail"] = detalle_por_estado(estado)
    return json_response(payload)


@require_POST
@transaction.atomic
def public_approve_verification_link(request, token):
    """POST /api/public/verificacion/<token>/aprobar/

    The client confirms the appointment took place: the appointment moves to
    ``CONFIRMADA`` with ``metodo_confirmacion = ENLACE`` and the link stops
    being actionable.
    """
    enlace = _enlace_bloqueado(token)
    if not enlace:
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )

    if enlace.estado != EnlaceVerificacionCita.Estado.PENDIENTE:
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )
    if enlace.expira_en <= timezone.now():
        enlace.estado = EnlaceVerificacionCita.Estado.EXPIRADO
        enlace.save(update_fields=["estado", "updated_at"])
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )

    cita = _cita_bloqueada(enlace.cita_id)
    if not cita:
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )
    if cita.estado != CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION:
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )

    cita.estado = CitaMedica.Estado.CONFIRMADA
    cita.metodo_confirmacion = CitaMedica.MetodoConfirmacion.ENLACE
    cita.verif_biometria = False
    cita.save()

    enlace.estado = EnlaceVerificacionCita.Estado.APROBADO
    enlace.usado_en = timezone.now()
    enlace.ip_origen = _request_ip(request)
    enlace.save(update_fields=["estado", "usado_en", "ip_origen", "updated_at"])

    EventoConfirmacionCita.objects.create(
        cita=cita,
        paciente=cita.operacion.paciente,
        sucursal=cita.sucursal,
        metodo=EventoConfirmacionCita.Metodo.ENLACE,
        confirmado_en=timezone.now(),
        ip_origen=_request_ip(request),
    )

    return json_response(
        {
            "detail": "Confirmacion registrada. Gracias por verificar tu cita.",
            "estado": EnlaceVerificacionCita.Estado.APROBADO,
        }
    )


@require_POST
@transaction.atomic
def public_reject_verification_link(request, token):
    """POST /api/public/verificacion/<token>/rechazar/

    The client does not recognise the session. The appointment stays in
    ``REALIZADA_PENDIENTE_VERIFICACION`` — nothing changes on the state
    machine — and the link stops being actionable.
    """
    enlace = _enlace_bloqueado(token)
    if not enlace:
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )

    if enlace.estado != EnlaceVerificacionCita.Estado.PENDIENTE:
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )
    if enlace.expira_en <= timezone.now():
        enlace.estado = EnlaceVerificacionCita.Estado.EXPIRADO
        enlace.save(update_fields=["estado", "updated_at"])
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )

    cita = _cita_bloqueada(enlace.cita_id)
    if not cita:
        return json_response(
            {"detail": "El enlace no existe o es invalido."}, status=404
        )
    if cita.estado != CitaMedica.Estado.REALIZADA_PENDIENTE_VERIFICACION:
        return json_response(
            {"detail": "Este enlace ya no esta disponible."}, status=409
        )

    enlace.estado = EnlaceVerificacionCita.Estado.RECHAZADO
    enlace.usado_en = timezone.now()
    enlace.ip_origen = _request_ip(request)
    enlace.save(update_fields=["estado", "usado_en", "ip_origen", "updated_at"])

    return json_response(
        {
            "detail": "Rechazaste la verificacion. La cita sigue pendiente de verificacion.",
            "estado": EnlaceVerificacionCita.Estado.RECHAZADO,
        }
    )
