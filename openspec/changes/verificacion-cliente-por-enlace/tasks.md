# Tasks: Verificación de cita por enlace

Branch: `feature/verificacion-cliente-por-enlace`
Base: `main`
Runner (backend): `wsl -e bash /mnt/c/Users/Desktop/AppData/Local/Temp/opencode/clinica-test.sh` (pytest, `DJANGO_SETTINGS_MODULE=config.settings`)
Runner (frontend): `npx tsc -b --pretty false` + `npm run lint` + `npx playwright test`

Delivery strategy: `ask-on-risk` (from `openspec/config.yaml`). Forecast is
~700 authored changed lines across backend + frontend, so the work is sliced
into two work-unit commits (backend, then frontend). Push / PR remain the
owner's decisions.

## Phase 1 — Backend

### 1.1 Modelo y migración

- [ ] **1.1.1** En `backend/operations/models.py`, agregar `EnlaceVerificacionCita` con `token` (unique, index, default `secrets.token_urlsafe(32)`), `cita` (FK CASCADE, `related_name="enlaces_verificacion"`), `estado` (choices `PENDIENTE|APROBADO|RECHAZADO|REVOCADO|EXPIRADO`), `expira_en`, `usado_en`, `ip_origen`, `creado_por` (FK `accounts.Usuario`, SET_NULL), `motivo`.
- [ ] **1.1.2** Agregar `ENLACE` a `CitaMedica.MetodoConfirmacion`, `CitaMedica.MetodoVerificacion` y `EventoConfirmacionCita.Metodo`. Mapear `ENLACE → metodo_verificacion = ENLACE` en `CitaMedica.save()`.
- [ ] **1.1.3** Agregar la setting `VERIFICACION_ENLACE_TTL_DIAS` (default `7`) y `VERIFICACION_ENLACE_BASE_URL` (default `BASE_URL`).

### 1.2 Endpoints de administración

- [ ] **1.2.1** En `backend/config/api_views.py`, agregar `admin_get_appointment_verification_link` (`GET`) y `admin_create_appointment_verification_link` (`POST`), ambos con `@admin_required` y `@transaction.atomic`.
- [ ] **1.2.2** El `POST` revoca el enlace `PENDIENTE` anterior de esa cita y crea uno nuevo con `expira_en = now() + TTL`. Responde `409` si la cita no está en `REALIZADA_PENDIENTE_VERIFICACION`, `404` si la cita no existe.
- [ ] **1.2.3** El `GET` devuelve el enlace más reciente sin crear nada; `enlace: null` si nunca hubo.
- [ ] **1.2.4** Registrar las rutas en `backend/config/api_urls.py`.
- [ ] **1.2.5** Revocar el enlace `PENDIENTE` en `admin_cancel_appointment_verification` y en `admin_cancel_appointment`.

### 1.3 Endpoints públicos

- [ ] **1.3.1** Crear `backend/config/public_api_views.py` con `GET /api/public/verificacion/<token>/`, `POST .../aprobar/` y `POST .../rechazar/`.
- [ ] **1.3.2** El `GET` devuelve `estado` + payload mínimo de cita (`codigo`, `paciente`, `procedimiento`, `fechaHora`, `sucursal`). `404` si el token no existe.
- [ ] **1.3.3** El `aprobar` bloquea el enlace y la cita con `select_for_update`, transiciona a `CONFIRMADA` con `metodo_confirmacion = ENLACE`, marca el enlace `APROBADO` y crea `EventoConfirmacionCita(metodo=ENLACE)`.
- [ ] **1.3.4** El `rechazar` deja la cita en `REALIZADA_PENDIENTE_VERIFICACION`, marca el enlace `RECHAZADO` y **no** crea `EventoConfirmacionCita`.
- [ ] **1.3.5** Ambos devuelven `409` cuando el enlace no es accionable (usado, revocado, expirado) o la cita ya no está pendiente.
- [ ] **1.3.6** Registrar el namespace público en `backend/config/urls.py`.

### 1.4 Tests backend

- [ ] **1.4.1** Crear `backend/tests/test_appointment_verification_link.py` con las clases `AdminVerificationLinkTests`, `PublicVerificationLinkTests` y `VerificationLinkRevocationTests`, siguiendo el patrón de `backend/tests/test_appointment_confirmation_flows.py`.
- [ ] **1.4.2** Cubrir: generación, 409 por estado inválido, 404, regeneración con revocación del anterior, inspección, 401, aprobación, rechazo, enlace ya usado, enlace expirado, enlace revocado, cita no pendiente, revocación por `cancelar-verificacion` y por `cancelar`.
- [ ] **1.4.3** Ejecutar la suite completa y comparar contra el baseline de `main` (fallos preexistentes) para no introducir regresiones.

### 1.5 Commit unidad de trabajo 1

- [ ] **1.5.1** `feat(api): add single-use verification link for pending appointments`

## Phase 2 — Frontend

### 2.1 Servicios y tipos

- [ ] **2.1.1** Crear `frontend/aesthetic-clinic/src/services/api/publicVerification.ts` con `getPublicVerification`, `approvePublicVerification` y `rejectPublicVerification`.
- [ ] **2.1.2** Agregar `getAdminVerificationLink` y `createAdminVerificationLink` a `frontend/aesthetic-clinic/src/services/api/admin.ts`.
- [ ] **2.1.3** Agregar los tipos correspondientes en `frontend/aesthetic-clinic/src/types/`.

### 2.2 Página pública

- [ ] **2.2.1** Crear `frontend/aesthetic-clinic/src/pages/public/VerificationLinkPage.tsx`: carga el enlace, muestra el detalle mínimo, ofrece aprobar / rechazar, y después del decision muestra el resultado sin acciones.
- [ ] **2.2.2** Registrar la ruta `/verificacion/:token` en `src/App.tsx`, fuera de los `RequireRole`.

### 2.3 UI admin

- [ ] **2.3.1** Crear `frontend/aesthetic-clinic/src/pages/admin/components/VerificationLinkModal.tsx`: muestra estado, URL, expiration y botón "Copiar link" (compone `window.location.origin + path`).
- [ ] **2.3.2** En `AdminOperationDetailPage.tsx`, agregar el botón "Generar link de verificación" para citas en `REALIZADA_PENDIENTE_VERIFICACION` y montar el modal.
- [ ] **2.3.3** En `ClientAppointmentSection.tsx`, lo mismo para `cms/clientes/:id`.

### 2.4 Verificación frontend

- [ ] **2.4.1** `npx tsc -b --pretty false` sin errores.
- [ ] **2.4.2** `npm run lint` sin errores nuevos.
- [ ] **2.4.3** `npx playwright test` — la suite existente sigue verde respecto del baseline.

### 2.5 Commit unidad de trabajo 2

- [ ] **2.5.1** `feat(frontend): add client verification link page and admin controls`

## Phase 3 — Cierre

- [ ] **3.1** Actualizar `openspec/specs/appointment-states/spec.md` con el nuevo canal de verificación por enlace (delta del spec vivo).
- [ ] **3.2** Reporte de verificación (`verify-report.md`) con los comandos ejecutados y sus resultados observados.
