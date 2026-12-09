"""``purge_media`` management command.

Deletes object-storage files that belong to database rows older than a
retention window, so the bucket (and the admin surfaces) do not keep
growing with documents nobody reads anymore.

The unit of retention is the **treatment**, not the client: every
treatment produces a new clinical document plus new photos, so the row
that owns the file is the anchor.

Guards (this command deletes stored data, so it fails closed):

* **dry-run by default** — nothing is deleted without ``--execute``;
* **tiers** — every prefix belongs to a tier and only the ``policy``
  tier runs without a flag:

  ===========  ==========================  ===================
  Tier         Prefixes                    Flag
  ===========  ==========================  ===================
  ``policy``   ``tickets_adjuntos/``,      (none)
               ``conversiones/borradores/``
  ``fiscal``   ``comprobantes_pagos/``,    ``--allow-fiscal``
               ``comprobantes_citas/``,
               ``facturas_gastos/``
  ``clinical`` ``fichas_clinicas/``,       ``--allow-clinical``
               ``citas/``, ``operaciones/``
  ===========  ==========================  ===================

  The clinical tier is backed by the paper archive (Bolivia, RM
  0090/2008 art. 5.1.6) and the fiscal tier by the accounting books,
  so neither is touched by accident.
* **hold list** — the clinical tier requires ``--skip-ids``: the
  expedientes that live in "seccion especial" (RM 0090 art. 32:
  requested by a court, external audit, expert report) must be listed
  there. If there are none, the operator has to say so explicitly with
  ``--sin-retencion-especial``; a hold list full of comments does not
  satisfy the requirement.
* **holds** — a payment that is not ``APROBADO`` keeps its receipt: a
  receipt under dispute is evidence, not garbage.
* **path check** — an object whose key does not start with the target
  prefix is never deleted (legacy rows can point anywhere).
* **skip list** — individual rows can be preserved by id; an
  unrecognised label aborts the run instead of failing open. The
  clinical tier lists the retained **records**
  (``clinical.FichaClinica:<id>``): every document of a retained record
  stays.
* **audit** — one ``AuditLog`` row per deleted object, written BEFORE
  the deletion (a purge that cannot be audited does not happen). If the
  deletion then fails, the row is annotated with the failure instead of
  claiming a purge that did not happen.
* **limit** — a cap on how many objects one run may delete.

The command works on whatever ``default_storage`` points at, so it
behaves the same on the local filesystem and on S3-compatible storage.

Side effects are deliberately avoided: the rows are released with a
queryset ``UPDATE``, not with ``save()``, so a storage clean-up never
recomputes quota states or flips a client's account state.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta

from django.apps import apps
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from audit.models import AuditLog
from audit.services import AuditWriteFailure, write_audit_log


@dataclass(frozen=True)
class _Target:
    """One (prefix, model, field) triple the command knows how to purge."""

    prefix: str
    model: str
    field: str
    age_field: str
    tier: str
    delete_row: bool = False
    hold: str = ""
    #: Model the operator lists in ``--skip-ids`` when it is not the model
    #: that holds the file: the clinical tier retains whole expedientes
    #: (``clinical.FichaClinica``), not single documents.
    skip_model: str = ""
    #: Relation used to reach the retained rows from the file rows.
    skip_relation: str = ""


#: Tier -> the flag that unlocks it. ``policy`` is unlocked by default.
_TIER_FLAGS = {
    "policy": None,
    "clinical": "--allow-clinical",
    "fiscal": "--allow-fiscal",
}

#: Every prefix the command may touch. ``pagos_qr/`` is deliberately
#: absent: it is a live configuration, not a historical document.
_TARGETS = (
    _Target(
        "tickets_adjuntos/",
        "notifications.TicketMessage",
        "adjunto",
        "created_at",
        "policy",
    ),
    _Target(
        "conversiones/borradores/",
        "customers.ProspectoConversionBorradorDocumento",
        "archivo",
        "uploaded_at",
        "policy",
        delete_row=True,
    ),
    _Target(
        "comprobantes_pagos/",
        "billing.PagoRealizado",
        "comprobante_url",
        "created_at",
        "fiscal",
        hold="payment_not_approved",
    ),
    _Target(
        "comprobantes_citas/",
        "billing.PagoCita",
        "comprobante_url",
        "created_at",
        "fiscal",
        hold="payment_not_approved",
    ),
    _Target(
        "facturas_gastos/",
        "billing.GastoSucursal",
        "factura",
        "created_at",
        "fiscal",
    ),
    _Target(
        "fichas_clinicas/",
        "clinical.FichaClinicaDocumento",
        "archivo",
        # La antiguedad la marca la ficha clinica (el expediente), no el
        # archivo: un documento subido hoy a una ficha de hace diez anos
        # sigue perteneciendo al expediente viejo.
        "ficha__fecha_ficha",
        "clinical",
        delete_row=True,
        # La retencion especial se declara por expediente, no por
        # documento: si la ficha esta en la lista, se conservan todos sus
        # documentos.
        skip_model="clinical.FichaClinica",
        skip_relation="ficha",
    ),
    _Target(
        "citas/",
        "operations.CitaMedica",
        "foto_antes",
        "fecha_hora",
        "clinical",
    ),
    _Target(
        "citas/",
        "operations.CitaMedica",
        "foto_despues",
        "fecha_hora",
        "clinical",
    ),
    _Target(
        "operaciones/",
        "operations.OperacionFoto",
        "imagen",
        "uploaded_at",
        "clinical",
        delete_row=True,
    ),
)


def _default_days() -> int:
    try:
        return int(os.getenv("MEDIA_PURGE_DAYS", "180"))
    except ValueError:
        return 180


def _tipo_campo_por_path(modelo, path: str) -> str:
    """Return the internal type of the field the age path points at.

    The age field may cross a relation (``ficha__fecha_ficha``): the
    clinical tier dates a document by its record, not by the upload.
    """
    partes = path.split("__")
    actual = modelo
    for indice, parte in enumerate(partes):
        campo = actual._meta.get_field(parte)
        if indice == len(partes) - 1:
            return campo.get_internal_type()
        if not campo.is_relation:
            return campo.get_internal_type()
        actual = campo.related_model
    return ""


def _etiquetas_conocidas() -> dict[str, str]:
    """Map every known model label (lowercase) to its canonical label."""
    etiquetas: dict[str, str] = {}
    for target in _TARGETS:
        for nombre in (target.model, target.skip_model):
            if not nombre:
                continue
            modelo = apps.get_model(nombre)
            canonica = f"{modelo._meta.app_label}.{modelo.__name__}"
            for variante in (canonica, canonica.lower(), modelo._meta.object_name.lower()):
                etiquetas[variante.lower()] = canonica
    return etiquetas


def _parse_skip_list(ruta: str) -> dict[str, set[int]]:
    """Parse ``app.Model:pk`` lines into ``{model_label: {pk, ...}}``.

    Labels are matched case-insensitively and in either convention
    (``billing.PagoRealizado`` or ``billing.pagorealizado``). An
    unrecognised label aborts the run: a typo must not fail open.
    """
    if not ruta:
        return {}
    conocidas = _etiquetas_conocidas()
    lista: dict[str, set[int]] = {}
    try:
        handle = open(ruta, encoding="utf-8")
    except OSError as exc:
        raise CommandError(
            "No se pudo abrir el archivo de --skip-ids (%s): %s" % (ruta, exc)
        )
    with handle:
        for cruda in handle:
            linea = cruda.strip()
            if not linea or linea.startswith("#"):
                continue
            modelo, _, pk = linea.rpartition(":")
            if not modelo or not pk:
                raise CommandError(
                    "Formato invalido en --skip-ids: %r (se espera app.Modelo:pk)" % linea
                )
            clave = modelo.strip().lower()
            if clave not in conocidas:
                raise CommandError(
                    "Modelo desconocido en --skip-ids: %r. Modelos conocidos: %s"
                    % (modelo.strip(), ", ".join(sorted(set(conocidas.values()))))
                )
            try:
                lista.setdefault(conocidas[clave], set()).add(int(pk))
            except ValueError:
                raise CommandError(
                    "Formato invalido en --skip-ids: %r (pk no numerico)" % linea
                )
    return lista


def _es_404(exc: Exception) -> bool:
    """True when the storage says the object does not exist.

    ``FileSystemStorage`` raises ``FileNotFoundError``; ``Boto3Storage``
    raises botocore's ``ClientError`` with a 404 status, which is a
    different exception entirely.
    """
    if isinstance(exc, FileNotFoundError):
        return True
    respuesta = getattr(exc, "response", None)
    if isinstance(respuesta, dict):
        estado = respuesta.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return estado == 404
    return False


def _bytes_humanos(total: int) -> str:
    if total <= 0:
        return "0 B"
    if total < 1024:
        return "%d B" % total
    if total < 1024 * 1024:
        return "%.1f KB" % (total / 1024)
    if total < 1024 * 1024 * 1024:
        return "%.1f MB" % (total / (1024 * 1024))
    return "%.2f GB" % (total / (1024 * 1024 * 1024))


class Command(BaseCommand):
    help = (
        "Elimina archivos del almacenamiento de objetos cuya fila asociada "
        "supera la ventana de retencion. Dry-run por defecto."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--older-than-days",
            type=int,
            default=_default_days(),
            help="Antiguedad maxima de la fila para que su archivo sea purgado.",
        )
        parser.add_argument(
            "--prefix",
            action="append",
            default=[],
            help=(
                "Restringe el purge a esta ruta (repetible). Por defecto solo "
                "el tier policy."
            ),
        )
        parser.add_argument(
            "--execute",
            action="store_true",
            help="Ejecuta el borrado. Sin este flag, solo informa.",
        )
        parser.add_argument(
            "--allow-clinical",
            action="store_true",
            help="Desbloquea el tier clinico (fichas_clinicas/, citas/, operaciones/).",
        )
        parser.add_argument(
            "--allow-fiscal",
            action="store_true",
            help="Desbloquea el tier fiscal (comprobantes y facturas).",
        )
        parser.add_argument(
            "--skip-ids",
            default="",
            help=(
                "Archivo con lineas app.Modelo:pk que no se deben borrar. "
                "Obligatorio para el tier clinico (retencion especial)."
            ),
        )
        parser.add_argument(
            "--sin-retencion-especial",
            action="store_true",
            help=(
                "Declara que no hay expedientes en retencion especial. "
                "Obligatorio para el tier clinico si la lista esta vacia."
            ),
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=1000,
            help=(
                "Maximo de candidatos procesados por corrida (0 = sin limite). "
                "Un fallo de storage consume presupuesto sin borrar."
            ),
        )

    # ---- helpers ---------------------------------------------------------

    def _modelo(self, target: _Target):
        return apps.get_model(target.model)

    def _candidatos(self, target: _Target, corte, skip_ids: dict[str, set[int]]):
        """Return the rows whose file is older than *corte*."""
        modelo = self._modelo(target)
        tipo = _tipo_campo_por_path(modelo, target.age_field)
        limite = corte.date() if tipo == "DateField" else corte

        consulta = modelo.objects.filter(
            ~Q(**{target.field: ""}), ~Q(**{target.field: None})
        ).filter(**{f"{target.age_field}__lt": limite})

        if target.hold == "payment_not_approved":
            # Only a SETTLED payment makes its receipt garbage. A receipt
            # that is pending, rejected or cancelled is evidence of a
            # dispute or of a refund: it stays.
            consulta = consulta.filter(estado_verificacion="APROBADO")

        etiqueta = f"{modelo._meta.app_label}.{modelo.__name__}"
        pids = skip_ids.get(etiqueta)
        if pids:
            consulta = consulta.exclude(pk__in=pids)
        if target.skip_model and target.skip_relation:
            # The retained rows are the parents (the medical record), so
            # every document of a retained record stays.
            retenidos = skip_ids.get(target.skip_model)
            if retenidos:
                consulta = consulta.exclude(
                    **{f"{target.skip_relation}__in": list(retenidos)}
                )
        return consulta.order_by(target.age_field, "pk")

    def _liberar_fila(self, target: _Target, fila):
        """Release the row that referenced the object.

        Uses a queryset UPDATE on purpose: ``save()`` would run the
        model's validation and its business side effects (recomputing
        quota states, flipping a client's account state). A storage
        clean-up must not do that.
        """
        modelo = self._modelo(target)
        if target.delete_row:
            fila.delete()
            return
        modelo.objects.filter(pk=fila.pk).update(**{target.field: ""})

    def _seleccionar(self, prefijos, allow_clinical: bool, allow_fiscal: bool):
        """Resolve the requested path prefixes into targets + tier checks."""
        if not prefijos:
            candidatos = [t for t in _TARGETS if t.tier == "policy"]
            filtro_ruta = None
        else:
            candidatos = [
                t
                for t in _TARGETS
                if any(p.startswith(t.prefix) or t.prefix.startswith(p) for p in prefijos)
            ]
            if not candidatos:
                raise CommandError(
                    "Ningun prefijo conocido coincide con: %s" % ", ".join(prefijos)
                )
            filtro_ruta = prefijos

        flags = {"clinical": allow_clinical, "fiscal": allow_fiscal}
        for target in candidatos:
            flag = _TIER_FLAGS[target.tier]
            if flag and not flags.get(target.tier):
                raise CommandError(
                    "El prefijo %s es de tier %s: requiere %s. "
                    "Revisa la politica de retencion antes de continuar."
                    % (target.prefix, target.tier, flag)
                )
        return candidatos, filtro_ruta

    # ---- command ---------------------------------------------------------

    def handle(self, *args, **options):
        dias = options["older_than_days"]
        ejecutar = options["execute"]
        limite = options["limit"]
        if dias <= 0:
            raise CommandError("--older-than-days debe ser mayor a cero.")
        if limite < 0:
            raise CommandError("--limit no puede ser negativo.")

        seleccionados, filtro_ruta = self._seleccionar(
            options["prefix"], options["allow_clinical"], options["allow_fiscal"]
        )
        skip_ids = _parse_skip_list(options["skip_ids"])

        if any(t.tier == "clinical" for t in seleccionados):
            if not skip_ids and not options["sin_retencion_especial"]:
                raise CommandError(
                    "El tier clinico requiere --skip-ids: los expedientes en "
                    "retencion especial (tribunales, auditoria externa, "
                    "peritaje; RM 0090/2008 art. 32) deben estar listados ahi. "
                    "Si no hay ninguno, declara --sin-retencion-especial."
                )
            if skip_ids and not any(skip_ids.values()):
                raise CommandError(
                    "La lista de --skip-ids no contiene ningun id: no hay "
                    "expedientes en retencion especial. Usa "
                    "--sin-retencion-especial para declararlo."
                )

        corte = timezone.now() - timedelta(days=dias)

        self.stdout.write(
            "Modo: %s | ventana: %s dias | corte: %s"
            % (
                "EJECUCION" if ejecutar else "DRY-RUN",
                dias,
                corte.strftime("%Y-%m-%d %H:%M"),
            )
        )

        borrados = 0
        fallidos = 0
        ausentes = 0
        procesados = 0
        bytes_borrados = 0
        total_candidatos = 0
        total_bytes = 0
        fuera_de_ruta = 0
        fuera_de_prefijo = 0
        pendientes_por_limite = 0
        ejemplos: list[str] = []

        for target in seleccionados:
            etiqueta = "%s.%s" % (target.model, target.field)
            validos = []
            bytes_objetivo = 0

            for fila in self._candidatos(target, corte, skip_ids):
                nombre = getattr(fila, target.field, None)
                nombre = getattr(nombre, "name", "") if nombre else ""
                if not nombre:
                    continue
                if filtro_ruta and not any(nombre.startswith(p) for p in filtro_ruta):
                    fuera_de_ruta += 1
                    continue
                if not nombre.startswith(target.prefix):
                    # A legacy row can point anywhere in the bucket. The
                    # target prefix is the contract: never delete outside it.
                    fuera_de_prefijo += 1
                    continue
                try:
                    tamano = default_storage.size(nombre)
                except Exception as exc:  # pragma: no cover - defensive
                    tamano = 0
                    if _es_404(exc):
                        # The row points at an object that is already gone.
                        ausentes += 1
                validos.append((fila, nombre, tamano))
                bytes_objetivo += tamano

            total_candidatos += len(validos)
            total_bytes += bytes_objetivo

            presupuesto = len(validos)
            if limite:
                # ``procesados`` counts candidates in BOTH modes, so the
                # dry-run projects the same budget the execution will use.
                presupuesto = max(0, limite - procesados)
            if presupuesto < len(validos):
                pendientes_por_limite += len(validos) - presupuesto

            for fila, nombre, tamano in validos[:presupuesto]:
                procesados += 1
                if len(ejemplos) < 10:
                    ejemplos.append(nombre)

                if not ejecutar:
                    continue

                # Audit BEFORE the deletion: a purge that cannot be audited
                # does not happen.
                try:
                    registro = write_audit_log(
                        user=None,
                        user_role="system",
                        action=AuditLog.Action.MEDIA_PURGED,
                        resource_path=nombre[:512],
                        resource_type=etiqueta[:128],
                        client_ip=None,
                        user_agent="manage.py purge_media days=%d" % dias,
                        expires_at=None,
                    )
                except AuditWriteFailure as exc:
                    raise CommandError(
                        "No se pudo registrar la auditoria del purge: %s. "
                        "Se detuvo la corrida: %d objeto(s) ya borrados."
                        % (exc, borrados)
                    )
                try:
                    default_storage.delete(nombre)
                except FileNotFoundError:
                    # Already gone (a previous run crashed between the
                    # delete and the release): nothing to delete, the row
                    # is released anyway.
                    self.stderr.write("El objeto ya no existia: %s" % nombre)
                except Exception as exc:  # pragma: no cover - defensive
                    fallidos += 1
                    self._anotar_fallo(registro, nombre, exc)
                    self.stderr.write(
                        self.style.ERROR(
                            "No se pudo borrar %s: %s (la fila se conserva)" % (nombre, exc)
                        )
                    )
                    continue
                try:
                    self._liberar_fila(target, fila)
                except Exception as exc:  # pragma: no cover - defensive
                    fallidos += 1
                    self._anotar_fallo(registro, nombre, exc)
                    self.stderr.write(
                        self.style.ERROR(
                            "Se borro %s pero no se pudo liberar la fila: %s"
                            % (nombre, exc)
                        )
                    )
                    continue
                borrados += 1
                bytes_borrados += tamano

            self.stdout.write(
                "  %-24s %s -> %d candidato(s), %s"
                % (target.prefix, etiqueta, len(validos), _bytes_humanos(bytes_objetivo))
            )

        if fuera_de_ruta:
            self.stdout.write(
                self.style.WARNING(
                    "%d objeto(s) omitidos: no estan en la ruta pedida." % fuera_de_ruta
                )
            )
        if fuera_de_prefijo:
            self.stdout.write(
                self.style.WARNING(
                    "%d objeto(s) omitidos: su ruta no empieza por el prefijo "
                    "del target." % fuera_de_prefijo
                )
            )
        if ausentes:
            self.stdout.write(
                self.style.WARNING(
                    "%d objeto(s) ya no existen en el almacenamiento." % ausentes
                )
            )

        if ejemplos:
            self.stdout.write("Ejemplos:")
            for nombre in ejemplos:
                self.stdout.write("  - %s" % nombre)

        if not ejecutar:
            planificados = total_candidatos - pendientes_por_limite
            self.stdout.write(
                "Resumen (dry-run): %d objeto(s) serian borrados, %s"
                % (planificados, _bytes_humanos(total_bytes))
            )
            if pendientes_por_limite:
                self.stdout.write(
                    self.style.WARNING(
                        "Con --limit=%d se borrarian %d de los %d candidatos; "
                        "%d quedan para la proxima corrida."
                        % (limite, planificados, total_candidatos, pendientes_por_limite)
                    )
                )
            return

        self.stdout.write(
            "Resumen: %d borrado(s), %d fallido(s), %s"
            % (borrados, fallidos, _bytes_humanos(bytes_borrados))
        )
        if pendientes_por_limite:
            self.stdout.write(
                self.style.WARNING(
                    "%d candidato(s) quedaron pendientes por el limite." % pendientes_por_limite
                )
            )

    def _anotar_fallo(self, registro, nombre: str, exc: Exception):
        """Annotate the audit row: the purge did NOT happen.

        The row was written before the deletion (fail closed), so a failed
        deletion must not leave it claiming a purge that did not occur.
        The value is truncated to the column width: SQLite does not enforce
        ``max_length`` but Postgres does, and the update would blow up.
        """
        motivo = "delete_failed: %s" % str(exc)
        try:
            AuditLog.objects.filter(pk=registro.pk).update(
                denial_reason=motivo[:64]
            )
        except Exception:  # pragma: no cover - defensive
            self.stderr.write(
                self.style.ERROR(
                    "No se pudo anotar el fallo en la auditoria de %s" % nombre
                )
            )
