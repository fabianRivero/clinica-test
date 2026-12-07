import { API_BASE_URL, postJsonNoBranch } from './apiClient'
import type {
  PublicVerificationDecisionResponse,
  PublicVerificationResponse,
} from '../../types/verification'

/**
 * Public verification-link API.
 *
 * These endpoints are unauthenticated: the opaque token in the URL IS the
 * credential (single use, expiring). The branch header is deliberately not
 * sent — whoever opens the link is not inside a branch context.
 */

/**
 * Read the state of the link.
 *
 * A link the client already used answers 404 with the very same body as an
 * unknown token ("El enlace no existe o es invalido."). The shared
 * `requestJsonNoBranch` would report the raw path and status instead
 * ("No se pudo cargar /api/public/verificacion/... (404)"), so this reads
 * the body itself: the page must show the clinic's wording, not an
 * internal URL.
 */
export async function getPublicVerification(token: string) {
  const path = `/api/public/verificacion/${encodeURIComponent(token)}/`
  const response = await fetch(`${API_BASE_URL}${path}`, {
    credentials: 'include',
    headers: { Accept: 'application/json' },
  })

  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: string }
      | null
    throw new Error(
      body?.detail || `No se pudo cargar el enlace de verificacion (${response.status})`,
    )
  }

  return (await response.json()) as PublicVerificationResponse
}

export function approvePublicVerification(token: string) {
  return postJsonNoBranch<PublicVerificationDecisionResponse>(
    `/api/public/verificacion/${encodeURIComponent(token)}/aprobar/`,
    {},
  )
}

export function rejectPublicVerification(token: string) {
  return postJsonNoBranch<PublicVerificationDecisionResponse>(
    `/api/public/verificacion/${encodeURIComponent(token)}/rechazar/`,
    {},
  )
}
