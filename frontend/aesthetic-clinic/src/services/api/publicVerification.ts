import { postJsonNoBranch, requestJsonNoBranch } from './apiClient'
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

export function getPublicVerification(token: string) {
  return requestJsonNoBranch<PublicVerificationResponse>(
    `/api/public/verificacion/${encodeURIComponent(token)}/`,
  )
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
