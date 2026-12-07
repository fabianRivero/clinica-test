# Design: Verificación de cita por enlace

## Context

El flujo actual de confirmación de una cita `REALIZADA_PENDIENTE_VERIFICACION` tiene tres salidas:

| Canal | Endpoint | Autenticación |
|---|---|---|
| Tablet | `POST /api/client/tablet/confirmar-procedimiento/` | Kiosco + sesión de cliente |
| Huella (DP4500) | `POST /api/integration/dp4500/citas/<id>/verificar/` | Sesión + token de agente |
| Manual (admin) | `POST /api/admin/citas/<id>/confirmar-biometria/` | Sesión de admin |

Los tres exigen que el cliente (o el admin) esté en la clínica, en el momento. Este diseño agrega un cuarto canal **asíncrono y remoto**: un enlace de un solo uso.

Decisión de diseño central: **el token es la credencial**. No se pide login al cliente. La mitigación es que el token (a) expira, (b) se invalida al primer uso, (c) se revoca al regenerarlo, y (d) se revoca cuando la cita se cancela o se revierte la verificación.

## Goals

- Permitir que el cliente confirme o rechace una cita pendiente desde su teléfono, sin sesión y sin estar en la clínica.
- Dejar traza auditable de quién generó el enlace, cuándo, desde qué IP y qué decidió el cliente.
- No romper ningún flujo existente.

## Non-Goals

- Envío automático del mensaje (WhatsApp/SMS/email).
- Multi-cita por enlace.
- Login del cliente en la página del enlace.

## Data model

```
operations.EnlaceVerificacionCita
  id           bigint PK
  cita_id      FK -> operations.citas_medicas.id        (CASCADE)
  token        varchar(64) UNIQUE, index               (secrets.token_urlsafe(32))
  estado       varchar(16)  PENDIENTE|APROBADO|RECHAZADO|REVOCADO|EXPIRADO
  expira_en    timestamptz
  usado_en     timestamptz NULL
  ip_origen    inet NULL
  creado_por_id FK -> accounts.usuarios.id             (SET NULL)
  motivo       varchar(200)
  created_at / updated_at
```

Invariantes:

1. `token` es único. Se genera con `secrets.token_urlsafe(32)` (43 chars, ~256 bits de entropía).
2. Como máximo **un** enlace en estado `PENDIENTE` por cita. Generar uno nuevo revoca (`estado = REVOCADO`) el anterior.
3. Un enlace deja de ser accionable cuando `estado != PENDIENTE` **o** `expira_en < now()`.
4. El borrado de la cita borra sus enlaces (`CASCADE`).

### Cambios en `CitaMedica`

- `MetodoConfirmacion.ENLACE = "ENLACE"` (max_length 16, cabe).
- `MetodoVerificacion.ENLACE = "ENLACE"`.
- `save()` mapea `metodo_confirmacion == ENLACE` → `metodo_verificacion == ENLACE` (antes caía en la rama `else` que deja `""`).

### Cambios en `EventoConfirmacionCita`

- `Metodo.ENLACE = "ENLACE"`. Solo se crea un evento cuando el cliente **aprueba** (es un evento de *confirmación*). El rechazo queda registrado en la fila del enlace (`estado = RECHAZADO`, `usado_en`, `ip_origen`).

## API surface

### Administración — `/api/admin/citas/<int:appointment_id>/enlace-verificacion/`

Ambos endpoints requieren sesión de admin (`@admin_required`).

**`GET`** — consulta, no muta.

```json
200 {
  "detail": "...",
  "enlace": {
    "id": 12,
    "estado": "PENDIENTE",
    "path": "/verificacion/<token>",
    "url": "https://app.dominio/verificacion/<token>",
    "expiraEn": "2026-12-13T18:00:00Z",
    "usadoEn": null,
    "creadoEn": "2026-12-06T18:00:00Z",
    "creadoPor": "admin.test",
    "motivo": ""
  }
}
```

`enlace` es `null` si la cita nunca tuvo un enlace. Se devuelve el **más reciente**, sea accionable o no.

**`POST`** — genera un enlace nuevo.

- `200` → el shape de arriba con `estado = "PENDIENTE"`.
- `404` → la cita no existe.
- `409` → la cita no está en `REALIZADA_PENDIENTE_VERIFICACION`:
  `{"detail": "Solo se puede generar el link de verificacion cuando la cita esta pendiente de verificacion."}`

Efectos: revoca el enlace `PENDIENTE` anterior de esa cita y crea el nuevo con `expira_en = now() + TTL`.

### Público — `/api/public/verificacion/<str:token>/`

Sin autenticación. El token es la credencial.

**`GET`** — estado y detalle mínimo de la cita.

```json
200 {
  "estado": "PENDIENTE",
  "expiraEn": "2026-12-13T18:00:00Z",
  "cita": {
    "codigo": "CIT-0012",
    "paciente": "María",
    "procedimiento": "Limpieza facial profunda",
    "fechaHora": "06/12 15:30",
    "sucursal": "Centro"
  }
}
```

Cuando el enlace fue revocado o expiró, el mismo `200` devuelve `estado` en
`REVOCADO` / `EXPIRADO` con un `detail` explicativo (el cliente todavía
tiene que pedir un enlace nuevo). Un enlace **usado** (`APROBADO` /
`RECHAZADO`) no lleva a ningún lado: responde `404` con el mismo body que un
token inexistente, así que no se puede distinguir uno del otro:

```json
404 {"detail": "El enlace no existe o es invalido."}
```

**`POST /aprobar/`** y **`POST /rechazar/`**

- `200` → `{"detail": "...", "estado": "APROBADO" | "RECHAZADO"}`.
- `404` → token inexistente.
- `409` → el enlace ya no es accionable (usado, revocado, expirado) **o** la cita ya no está en `REALIZADA_PENDIENTE_VERIFICACION`:
  `{"detail": "Este enlace ya no esta disponible."}`

### Revocación por cambio de estado de la cita

- `POST /api/admin/citas/<id>/cancelar-verificacion/` → revoca el enlace `PENDIENTE` (la cita vuelve a `PROGRAMADA`).
- `POST /api/admin/citas/<id>/cancelar/` → revoca el enlace `PENDIENTE` (la cita queda `CANCELADA`).

## Sequences

### Aprobación

```
Cliente (navegador)          Backend                     DB
    │  GET /api/public/verificacion/<token>/
    │──────────────────────────────>│
    │                               │ SELECT enlace (FOR UPDATE)
    │                               │ SELECT cita
    │  200 {estado, cita}
    │<──────────────────────────────│
    │
    │  POST /api/public/verificacion/<token>/aprobar/
    │──────────────────────────────>│
    │                               │ BEGIN
    │                               │ SELECT enlace FOR UPDATE
    │                               │   estado != PENDIENTE -> 409
    │                               │   expira_en < now()   -> 409
    │                               │ SELECT cita FOR UPDATE
    │                               │   estado != RPV -> 409
    │                               │ UPDATE cita estado=CONFIRMADA
    │                               │   metodo_confirmacion=ENLACE
    │                               │ UPDATE enlace estado=APROBADO,
    │                               │   usado_en=now, ip_origen
    │                               │ INSERT EventoConfirmacionCita(metodo=ENLACE)
    │                               │ COMMIT
    │  200 {estado: "APROBADO"}
    │<──────────────────────────────│
```

### Rechazo

Idéntico salvo que la `UPDATE cita` **no** ocurre: la cita queda en
`REALIZADA_PENDIENTE_VERIFICACION` y solo se actualiza el enlace
(`estado = RECHAZADO`, `usado_en`, `ip_origen`). No se crea
`EventoConfirmacionCita` (no hubo confirmación).

### Regeneración del enlace

```
Admin                     Backend                                DB
  │ POST /api/admin/citas/<id>/enlace-verificacion/
  │──────────────────────────────>│
  │                               │ BEGIN
  │                               │ SELECT cita -> estado != RPV -> 409
  │                               │ UPDATE enlaces SET estado=REVOCADO
  │                               │   WHERE cita_id=<id> AND estado=PENDIENTE
  │                               │ INSERT enlace(token, expira_en=now+TTL)
  │                               │ COMMIT
  │ 200 {enlace: {url, ...}}
  │<──────────────────────────────│
```

## Concurrencia

- La fila del enlace se bloquea con `select_for_update(of=("self",))` dentro de
  `transaction.atomic()` en los tres endpoints públicos y en el admin. Dos
  aprobaciones simultáneas del mismo token: la segunda ve `estado = APROBADO` y
  recibe `409`.
- La fila de la cita se bloquea igual antes de transicionar.

## Seguridad

| Riesgo | Mitigación |
|---|---|
| Link reenviado a un tercero | Token de 256 bits, expira (7 días), un solo uso, revocable. Riesgo residual aceptado por el owner. |
| Exposición de datos clínicos | La página pública solo expone nombre, fecha/hora, procedimiento y sucursal. Nunca notas, fotos, pagos ni ficha. |
| Fuerza bruta del token | 43 chars de entropía de `secrets` — no es atacable de forma práctica. |
| CSRF en los POST públicos | La SPA pide el token CSRF a `/api/auth/csrf/` y lo manda en `X-CSRFToken`. Mismo origen en dev (proxy de Vite), producción (nginx) y Netlify. |
| Host header injection | El backend nunca usa el `Host` de la request para construir el enlace: devuelve `path` (relativo) y `url` (desde `VERIFICACION_ENLACE_BASE_URL`). El frontend compone el enlace final con `window.location.origin`. |

## Configuración

| Variable | Default | Uso |
|---|---|---|
| `DJANGO_VERIFICACION_ENLACE_TTL_DIAS` | `7` | Vigencia del enlace. |
| `DJANGO_VERIFICACION_ENLACE_BASE_URL` | `DJANGO_BASE_URL` | Origen absoluto para el campo `url` (informativo). |

## Frontend

### Ruta pública

```
<Route path="/verificacion/:token" element={<VerificationLinkPage />} />
```

Se registra **fuera** de cualquier `RequireRole`. El `AuthProvider` ya tolera
usuarios no autenticados (la ruta `/tablet` es pública), así que el bootstrap
de la app no cambia.

En dev la sirve el fallback SPA de Vite; en producción el `try_files ...
/index.html` de nginx; en Netlify el redirect `/* -> /index.html`. Las tres
rutas ya existen hoy.

### Componentes

- `src/services/api/publicVerification.ts` — `getPublicVerification(token)`, `approvePublicVerification(token)`, `rejectPublicVerification(token)`.
- `src/services/api/admin.ts` — `getAdminVerificationLink(appointmentId)`, `createAdminVerificationLink(appointmentId)`.
- `src/pages/public/VerificationLinkPage.tsx` — pantalla pública.
- `src/pages/admin/components/VerificationLinkModal.tsx` — modal admin con el enlace y "Copiar link".

### Superficie admin

Botón **"Generar link de verificación"** en la fila de la cita cuando
`estado === REALIZADA_PENDIENTE_VERIFICACION`, en:

- `cms/operaciones/:id` (`AdminOperationDetailPage.tsx`)
- `cms/clientes/:id` (`ClientAppointmentSection.tsx`)

## Alternativas descartadas

| Alternativa | Por qué no |
|---|---|
| Login del cliente en la página | Rompe el flujo de WhatsApp cuando el cliente no recuerda su contraseña. |
| PIN corto dictado por WhatsApp | Agrega fricción y un canal más que analizar; el owner eligió token único. |
| Link por cliente (varias citas) | Amplía el alcance del enlace y complica la revocación. |
| Envío automático por WhatsApp/email | No existe integración de mensajería en el proyecto. |
| Reutilizar `EventoConfirmacionCita` para el rechazo | Ese modelo es un evento de *confirmación*; forzar un rechazo ahí ensucia el contrato de auditoría. |
