/**
 * Types for the client verification link.
 *
 * The link is the credential: an admin generates it for an appointment in
 * `REALIZADA_PENDIENTE_VERIFICACION` and hands it to the client, who opens
 * it and either approves or rejects the verification. The link is single
 * use and it expires.
 */

export type VerificationLinkState =
  | 'PENDIENTE'
  | 'APROBADO'
  | 'RECHAZADO'
  | 'REVOCADO'
  | 'EXPIRADO'

/** Verification link as seen by the admin surfaces. */
export interface VerificationLink {
  id: number
  estado: VerificationLinkState
  /** Relative SPA path (`/verificacion/<token>`). */
  path: string
  /** Absolute URL built from the configured base URL (informational). */
  url: string
  expiraEn: string | null
  usadoEn: string | null
  creadoEn: string | null
  creadoPor: string
  motivo: string
}

export interface AdminVerificationLinkResponse {
  detail: string
  enlace: VerificationLink | null
}

/** Minimal, non-clinical payload shown on the public page. */
export interface PublicVerificationCita {
  codigo: string
  paciente: string
  procedimiento: string
  fechaHora: string
  sucursal: string
}

export interface PublicVerificationResponse {
  estado: VerificationLinkState
  expiraEn: string | null
  cita: PublicVerificationCita
  detail?: string
}

export interface PublicVerificationDecisionResponse {
  detail: string
  estado: VerificationLinkState
}
