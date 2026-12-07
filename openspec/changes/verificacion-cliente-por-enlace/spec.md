# Verificación de cita por enlace — Specification

## Overview

This spec adds an asynchronous confirmation channel for appointments in
`REALIZADA_PENDIENTE_VERIFICACION`: a single-use link that the admin
generates, copies, and hands to the client (WhatsApp, SMS, email). The client
opens it and either **approves** the appointment (→ `CONFIRMADA`) or
**rejects** the verification (→ the appointment stays
`REALIZADA_PENDIENTE_VERIFICACION`). Either way the link becomes unusable.

The existing channels (tablet, biometric, manual admin) are unchanged.

## Goals

- Let the client confirm or reject a pending appointment from their phone,
  with no session and without being physically present.
- Keep an auditable trail of the decision (who generated the link, when, from
  which IP, and what the client chose).
- Never let a link approve an appointment that is not pending verification.

## Non-Goals

- Sending the link automatically (no messaging integration exists in the
  project). The admin copies it.
- Requiring the client to log in.
- A link that covers more than one appointment.
- Changing the appointment state machine values.

## Data Model Requirements

### Requirement: `EnlaceVerificacionCita` model

The system MUST provide a model `operations.EnlaceVerificacionCita` with a
unique `token`, a foreign key to the appointment, an `estado`, an `expira_en`,
a `usado_en`, an `ip_origen`, a `creado_por` and a `motivo`.

The `estado` field MUST support the values `PENDIENTE`, `APROBADO`,
`RECHAZADO`, `REVOCADO` and `EXPIRADO`.

The system MUST NOT allow more than one `PENDIENTE` link per appointment.

#### Scenario: Link row records its provenance

- GIVEN an admin generated a link for a pending appointment
- WHEN the link row is read
- THEN it MUST carry `creado_por` pointing at the admin user
- AND it MUST carry `expira_en` set to the configured TTL ahead of the creation time
- AND `usado_en` MUST be `null` and `estado` MUST be `PENDIENTE`.

### Requirement: `ENLACE` verification method

`CitaMedica.MetodoConfirmacion` MUST provide the value `ENLACE`.
`CitaMedica.MetodoVerificacion` MUST provide the value `ENLACE`.
`EventoConfirmacionCita.Metodo` MUST provide the value `ENLACE`.

When an appointment is saved with `metodo_confirmacion = ENLACE`, its
`metodo_verificacion` MUST be `ENLACE`.

#### Scenario: Appointment saved with the ENLACE method

- GIVEN an appointment with `estado = CONFIRMADA` and `metodo_confirmacion = ENLACE`
- WHEN the appointment is saved
- THEN `metodo_verificacion` MUST be `ENLACE`
- AND the appointment MUST pass validation.

## Administration API Requirements

### Requirement: Generate a verification link

The system MUST expose `POST /api/admin/citas/<int:appointment_id>/enlace-verificacion/`
that creates a single-use verification link for an appointment in
`REALIZADA_PENDIENTE_VERIFICACION` and returns it.

The response MUST contain the link `path` (a relative URL) and its absolute
`url`.

Generating a link MUST revoke any previously `PENDIENTE` link of the same
appointment.

The endpoint MUST require an authenticated admin.

#### Scenario: Admin generates a link for a pending appointment

- GIVEN an appointment in `REALIZADA_PENDIENTE_VERIFICACION`
- WHEN the admin POSTs to `/api/admin/citas/<id>/enlace-verificacion/`
- THEN the response status MUST be `200`
- AND the response MUST contain `enlace.path` starting with `/verificacion/`
- AND `enlace.estado` MUST be `PENDIENTE`
- AND `enlace.expiraEn` MUST be set
- AND exactly one link for that appointment MUST be in state `PENDIENTE`.

#### Scenario: Admin generates a link for an appointment that is not pending verification

- GIVEN an appointment in `PROGRAMADA` or `CONFIRMADA`
- WHEN the admin POSTs to `/api/admin/citas/<id>/enlace-verificacion/`
- THEN the response status MUST be `409`
- AND no link MUST be created.

#### Scenario: Admin regenerates a link

- GIVEN an appointment with a `PENDIENTE` link
- WHEN the admin POSTs to `/api/admin/citas/<id>/enlace-verificacion/` again
- THEN the previous link MUST be in state `REVOCADO`
- AND a new link MUST be in state `PENDIENTE`
- AND the new link MUST carry a different `token`.

#### Scenario: Unauthenticated request is rejected

- GIVEN no authenticated admin session
- WHEN a client POSTs to `/api/admin/citas/<id>/enlace-verificacion/`
- THEN the response status MUST be `401`.

### Requirement: Inspect the current verification link

The system MUST expose `GET /api/admin/citas/<int:appointment_id>/enlace-verificacion/`
that returns the most recent link of the appointment **without creating one**.

When the appointment never had a link, `enlace` MUST be `null`.

#### Scenario: Admin inspects a pending link

- GIVEN an appointment with a `PENDIENTE` link
- WHEN the admin GETs `/api/admin/citas/<id>/enlace-verificacion/`
- THEN the response status MUST be `200`
- AND `enlace.estado` MUST be `PENDIENTE`
- AND `enlace.url` MUST be present.

#### Scenario: Admin inspects an appointment with no link

- GIVEN an appointment that never had a link
- WHEN the admin GETs `/api/admin/citas/<id>/enlace-verificacion/`
- THEN the response status MUST be `200`
- AND `enlace` MUST be `null`.

### Requirement: Link invalidation on appointment state change

When an administrator cancels the verification of an appointment
(`POST /api/admin/citas/<id>/cancelar-verificacion/`) or cancels the
appointment (`POST /api/admin/citas/<id>/cancelar/`), the system MUST revoke
the `PENDIENTE` link of that appointment.

#### Scenario: Cancelling the verification revokes the link

- GIVEN an appointment in `REALIZADA_PENDIENTE_VERIFICACION` with a `PENDIENTE` link
- WHEN the admin POSTs to `/api/admin/citas/<id>/cancelar-verificacion/`
- THEN the link MUST be in state `REVOCADO`
- AND the appointment MUST be back in `PROGRAMADA`.

#### Scenario: Cancelling the appointment revokes the link

- GIVEN an appointment in `REALIZADA_PENDIENTE_VERIFICACION` with a `PENDIENTE` link
- WHEN the admin POSTs to `/api/admin/citas/<id>/cancelar/`
- THEN the link MUST be in state `REVOCADO`.

## Public API Requirements

### Requirement: Public link inspection

The system MUST expose `GET /api/public/verificacion/<str:token>/` without
requiring authentication.

The response MUST contain the link `estado` and a minimal `cita` payload with
the client name, the appointment date/time, the procedure and the branch.

The public payload MUST NOT include appointment notes, photos, payments,
medical records or any other clinical data.

An unknown token MUST return `404`.

A known but unusable token MUST still return `200` with its terminal state so
the page can explain what happened.

#### Scenario: Client opens a valid link

- GIVEN a `PENDIENTE` link for an appointment
- WHEN an unauthenticated client GETs `/api/public/verificacion/<token>/`
- THEN the response status MUST be `200`
- AND `estado` MUST be `PENDIENTE`
- AND `cita.paciente`, `cita.fechaHora`, `cita.procedimiento` and `cita.sucursal` MUST be populated.

#### Scenario: Client opens an unknown link

- GIVEN a token that does not exist
- WHEN an unauthenticated client GETs `/api/public/verificacion/<token>/`
- THEN the response status MUST be `404`.

#### Scenario: Client opens an already used link

- GIVEN a link whose state is `APROBADO`
- WHEN an unauthenticated client GETs `/api/public/verificacion/<token>/`
- THEN the response status MUST be `200`
- AND `estado` MUST be `APROBADO`.

### Requirement: Approve the verification through the link

The system MUST expose `POST /api/public/verificacion/<str:token>/aprobar/`
without requiring authentication.

On success it MUST set the appointment to `CONFIRMADA` with
`metodo_confirmacion = ENLACE`, set the link to `APROBADO` with `usado_en`
and `ip_origen`, and create an `EventoConfirmacionCita` with
`metodo = ENLACE`.

After a successful approval the link MUST NOT be usable again.

#### Scenario: Client approves the appointment

- GIVEN a `PENDIENTE` link for an appointment in `REALIZADA_PENDIENTE_VERIFICACION`
- WHEN the client POSTs to `/api/public/verificacion/<token>/aprobar/`
- THEN the response status MUST be `200`
- AND the appointment MUST be in `CONFIRMADA`
- AND the appointment `metodo_confirmacion` MUST be `ENLACE`
- AND the link MUST be in state `APROBADO` with `usado_en` set
- AND exactly one `EventoConfirmacionCita` MUST exist for the appointment with `metodo = ENLACE`.

#### Scenario: Client approves through an already used link

- GIVEN a link whose state is `APROBADO`
- WHEN the client POSTs to `/api/public/verificacion/<token>/aprobar/`
- THEN the response status MUST be `409`
- AND the appointment state MUST NOT change.

#### Scenario: Client approves through a revoked link

- GIVEN a link whose state is `REVOCADO`
- WHEN the client POSTs to `/api/public/verificacion/<token>/aprobar/`
- THEN the response status MUST be `409`
- AND the appointment MUST remain in `REALIZADA_PENDIENTE_VERIFICACION`.

#### Scenario: Client approves through an expired link

- GIVEN a `PENDIENTE` link whose `expira_en` is in the past
- WHEN the client POSTs to `/api/public/verificacion/<token>/aprobar/`
- THEN the response status MUST be `409`
- AND the appointment MUST remain in `REALIZADA_PENDIENTE_VERIFICACION`.

#### Scenario: Client approves an appointment that is no longer pending

- GIVEN a `PENDIENTE` link for an appointment in `PROGRAMADA`
- WHEN the client POSTs to `/api/public/verificacion/<token>/aprobar/`
- THEN the response status MUST be `409`
- AND the appointment MUST remain in `PROGRAMADA`.

### Requirement: Reject the verification through the link

The system MUST expose `POST /api/public/verificacion/<str:token>/rechazar/`
without requiring authentication.

On success it MUST leave the appointment in
`REALIZADA_PENDIENTE_VERIFICACION`, set the link to `RECHAZADO` with
`usado_en` and `ip_origen`, and MUST NOT create an
`EventoConfirmacionCita`.

After a successful rejection the link MUST NOT be usable again.

#### Scenario: Client rejects the verification

- GIVEN a `PENDIENTE` link for an appointment in `REALIZADA_PENDIENTE_VERIFICACION`
- WHEN the client POSTs to `/api/public/verificacion/<token>/rechazar/`
- THEN the response status MUST be `200`
- AND the appointment MUST still be in `REALIZADA_PENDIENTE_VERIFICACION`
- AND the link MUST be in state `RECHAZADO` with `usado_en` set
- AND no `EventoConfirmacionCita` MUST exist for the appointment.

#### Scenario: Client rejects through an already used link

- GIVEN a link whose state is `RECHAZADO`
- WHEN the client POSTs to `/api/public/verificacion/<token>/rechazar/`
- THEN the response status MUST be `409`.

### Requirement: Link is single-use

After the client approves or rejects, the link MUST NOT accept any further
decision, and the public inspection endpoint MUST answer `404` — a used link
leads nowhere and is indistinguishable from a token that never existed.

#### Scenario: Link is unusable after approval

- GIVEN a link that the client already approved
- WHEN the client POSTs to `/api/public/verificacion/<token>/rechazar/`
- THEN the response status MUST be `409`
- AND the appointment MUST remain in `CONFIRMADA`.

#### Scenario: Used link leads nowhere

- GIVEN a link the client already approved or rejected
- WHEN the client GETs `/api/public/verificacion/<token>/`
- THEN the response status MUST be `404`
- AND the body MUST be `{"detail": "El enlace no existe o es invalido."}`.

#### Scenario: Void link still explains itself

- GIVEN a link that was revoked by the clinic or whose TTL passed
- WHEN the client GETs `/api/public/verificacion/<token>/`
- THEN the response status MUST be `200`
- AND the body MUST contain `estado` (`REVOCADO` / `EXPIRADO`) and an
  explanatory `detail`.

## Frontend Requirements

### Requirement: Public verification page

The system MUST expose the route `/verificacion/:token` outside any
authenticated-only route guard, rendering a page that shows the minimal
appointment detail and two actions: approve and reject.

After a decision, the page MUST show the outcome and MUST NOT offer the
actions again.

#### Scenario: Client opens the link and decides

- GIVEN the client opens `/verificacion/<token>` with a `PENDIENTE` link
- THEN the page MUST show the client name, date/time, procedure and branch
- AND the page MUST offer an approve action and a reject action.

#### Scenario: Client already used the link

- GIVEN the client opens `/verificacion/<token>` with a link the client
  already approved or rejected
- THEN the page MUST render the not-found block (the link leads nowhere)
- AND the page MUST NOT offer the approve or reject actions.

### Requirement: Admin generates and copies the link

The admin pages MUST offer a "Generar link de verificación" action for
appointments in `REALIZADA_PENDIENTE_VERIFICACION`, and MUST display the
resulting link with a "Copiar link" action.

The copied link MUST point to the SPA route `/verificacion/<token>` on the
same origin as the running admin application.

#### Scenario: Admin copies the link

- GIVEN the admin opens the verification link modal for a pending appointment
- WHEN the admin clicks "Generar link de verificación" and then "Copiar link"
- THEN the clipboard MUST contain a URL ending in `/verificacion/<token>`
- AND the URL origin MUST match the origin of the running admin application.

#### Scenario: Admin regenerates a used link

- GIVEN an appointment whose link was already approved
- WHEN the admin opens the verification link modal
- THEN the modal MUST show the terminal state of the used link
- AND the admin MUST be able to generate a new link for the same appointment.
