# Proposal: Verificación de cita por enlace

## Why

Hoy el cliente confirma que su cita se realizó **únicamente** desde la interfaz de tablet (`POST /api/client/tablet/confirmar-procedimiento/`). Ese canal exige que el cliente esté físicamente en la clínica, frente al kiosko, con un dispositivo autenticado.

En la práctica eso deja una ventana grande sin cubrir: la cita ya quedó en `REALIZADA_PENDIENTE_VERIFICACION` (el admin la marcó al cerrar la sesión) pero el cliente no puede confirmar porque no está en la clínica, o porque la tablet está ocupada, ocupada por otro cliente, o simplemente no enchufa. La cita queda colgada en `REALIZADA_PENDIENTE_VERIFICACION` hasta que alguien la resuelve a mano por el panel de administración.

Este cambio agrega un **segundo canal de confirmación**: un enlace de un solo uso que el admin genera sobre la cita pendiente, copia y manda al cliente (WhatsApp, SMS, email). El cliente abre el enlace en su teléfono, ve una pantalla con el detalle mínimo de su cita, y decide:

- **Confirmar** → la cita pasa a `CONFIRMADA` con `metodo_confirmacion = ENLACE`.
- **Rechazar** → la cita **sigue** en `REALIZADA_PENDIENTE_VERIFICACION` (nada cambia del lado del estado), pero queda registrado que el cliente no reconoce la sesión.

En ambos casos el enlace queda **inutilizado**: es de un solo uso.

## What changes

### Backend

- Nuevo modelo `operations.EnlaceVerificacionCita`:
  - `token` (único, indexado), `cita` (FK), `estado` (`PENDIENTE` | `APROBADO` | `RECHAZADO` | `REVOCADO` | `EXPIRADO`), `expira_en`, `usado_en`, `ip_origen`, `creado_por`, `motivo`.
- Nuevo valor `ENLACE` en `CitaMedica.MetodoConfirmacion`, `CitaMedica.MetodoVerificacion` y `EventoConfirmacionCita.Metodo`. `CitaMedica.save()` mapea `ENLACE → metodo_verificacion = ENLACE`.
- Nuevos endpoints de administración bajo `/api/admin/citas/<id>/enlace-verificacion/`:
  - `GET` → estado del enlace vigente (sin crearlo).
  - `POST` → genera un enlace nuevo; **revoca** el enlace pendiente anterior de esa cita.
- Nuevos endpoints públicos (sin autenticación) bajo `/api/public/verificacion/<token>/`:
  - `GET` → estado del enlace + detalle mínimo de la cita.
  - `POST /aprobar/` → aprueba la verificación.
  - `POST /rechazar/` → rechaza la verificación.
- `POST /api/admin/citas/<id>/cancelar-verificacion/` revoca el enlace pendiente de esa cita (la cita vuelve a `PROGRAMADA`, el enlace ya no debe servir).
- `POST /api/admin/citas/<id>/cancelar/` revoca el enlace pendiente de esa cita.

### Frontend

- Nueva ruta **pública** `/verificacion/:token` (`VerificationLinkPage`), fuera de cualquier `RequireRole`.
- Nuevo servicio `src/services/api/publicVerification.ts`.
- Nuevo modal `VerificationLinkModal` (admin) con el enlace, botón **Copiar link** y el estado del enlace.
- Botón **"Generar link de verificación"** en las filas de cita `REALIZADA_PENDIENTE_VERIFICACION` de `cms/operaciones/:id` y `cms/clientes/:id`.

## Out of scope

- Envío automático del enlace (WhatsApp/SMS/email): **no** hay integración de mensajería en el proyecto. El admin copia el enlace y lo manda por su cuenta. Solo se entrega el botón "Copiar link".
- Login del cliente en la página del enlace. Decisión tomada: **el token ES la credencial** (single-use + expiración). Un enlace reenviado a un tercero permite a ese terceros aprobar la cita; es el trade-off aceptado para que el flujo por WhatsApp funcione sin fricción.
- Un enlace que cubra varias citas del mismo cliente: el enlace es **por cita**.
- Notificaciones automáticas al admin cuando el cliente aprueba o rechaza (el estado se ve consultando el enlace).
- Cambios en el flujo de tablet.

## User experience

### Admin (`cms/operaciones/:id` y `cms/clientes/:id`)

1. El admin marca la cita como "Cambiar a pendiente de verificación".
2. En la fila de esa cita aparece el botón **"Generar link de verificación"**.
3. Al pulsarlo se abre un modal con el enlace completo, un botón **"Copiar link"** y la fecha de expiración.
4. El admin pega el enlace en WhatsApp y lo manda al cliente.
5. Si el cliente ya usó el enlace, el modal (al reabrirlo) muestra el estado: *Aprobado*, *Rechazado*, *Expirado* o *Revocado*, y permite generar uno nuevo.
6. Si el admin pulsa "Generar link" cuando ya hay uno vigente, se genera uno **nuevo** y el anterior queda revocado (solo el último sirve).

### Cliente

1. Abre el enlace en su teléfono → pantalla con sus datos mínimos (nombre, fecha/hora, procedimiento, sucursal).
2. Dos botones: **"Sí, realicé la cita"** (aprobar) y **"No, no realicé la cita"** (rechazar).
3. Tras decidir ve un mensaje final y la pantalla deja de ser accionable. Si vuelve a abrir el mismo enlace, ve que ya fue utilizado.

## Affected users and permissions

- **Admin general / admin de sucursal**: puede generar y consultar el enlace de las citas de su ámbito.
- **Cliente**: sin sesión iniciada. El enlace es la credencial.
- **Especialista**: sin cambios.

## Risks and mitigations

- **Enlace reenviado a un tercero**: mitigado con expiración (7 días por defecto), un solo uso y revocación al regenerar. Riesgo residual aceptado por decisión del owner.
- **Filtración de datos clínicos por un enlace filtrado**: la página pública expone **solo** el detalle mínimo (nombre del cliente, fecha/hora, procedimiento, sucursal). No expone notas, fotos, pagos, ni ficha clínica.
- **Doble confirmación concurrente** (el cliente abre el enlace en dos pestañas): la fila del enlace se bloquea con `select_for_update` dentro de la transacción; la segunda request recibe `409`.
- **Cita revertida a `PROGRAMADA` con enlace vivo**: `cancelar-verificacion` y `cancelar` revocan el enlace.

## Rollback plan

- Los endpoints públicos se pueden desmontar quitando dos `path(...)` de `config/urls.py`.
- La UI admin se revierte borrando el botón y el modal.
- La migración del modelo es aditiva (tabla nueva + `AlterField` de `choices`); el revert es `migrate operations 0031`.

## Open questions

Resuelto durante el planeamiento:

1. **¿Cómo se prueba que quien abre el enlace es el cliente?** → Solo con el token (decisión del owner). Un solo uso + expiración + revocación.
2. **¿Cuánto vive el enlace?** → 7 días por defecto, configurable con `DJANGO_VERIFICACION_ENLACE_TTL_DIAS`.
3. **¿Qué método de confirmación se registra?** → `ENLACE`, un valor nuevo en `MetodoConfirmacion` / `MetodoVerificacion` / `EventoConfirmacionCita.Metodo`, para que el admin pueda distinguir una confirmación por enlace de una por tablet o por huella.
4. **¿El enlace se genera solo o a pedido?** → A pedido (botón explícito). Generarlo automáticamente al cambiar el estado obligaría a la clínica a emitir un enlace que quizá no va a usar.
