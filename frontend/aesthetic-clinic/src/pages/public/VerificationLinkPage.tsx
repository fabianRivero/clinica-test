import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'

import {
  approvePublicVerification,
  getPublicVerification,
  rejectPublicVerification,
} from '../../services/api/publicVerification'
import type {
  PublicVerificationDecisionResponse,
  PublicVerificationResponse,
  VerificationLinkState,
} from '../../types/verification'

type LoadState = 'loading' | 'ready' | 'not-found'

const STATE_LABELS: Record<VerificationLinkState, string> = {
  PENDIENTE: 'Pendiente',
  APROBADO: 'Confirmada',
  RECHAZADO: 'Rechazada',
  REVOCADO: 'Revocado',
  EXPIRADO: 'Expirado',
}

/**
 * Public page behind the verification link (`/verificacion/:token`).
 *
 * The client opens the link, sees the minimal detail of their appointment
 * and either approves it (the cita becomes CONFIRMADA) or rejects the
 * verification (the cita stays pending). Either way the link stops being
 * actionable, so the page shows the outcome instead of the buttons.
 */
export function VerificationLinkPage() {
  const { token } = useParams<{ token: string }>()
  const [loadState, setLoadState] = useState<LoadState>('loading')
  const [link, setLink] = useState<PublicVerificationResponse | null>(null)
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [outcome, setOutcome] = useState('')

  const applySuccess = useCallback((response: PublicVerificationResponse) => {
    setLink(response)
    setLoadState('ready')
  }, [])

  const applyError = useCallback((requestError: unknown) => {
    setLink(null)
    setLoadState('not-found')
    setError(
      requestError instanceof Error
        ? requestError.message
        : 'El enlace no existe o es invalido.',
    )
  }, [])

  // Initial load. The state updates happen inside the promise handlers (not
  // synchronously in the effect body) so React does not cascade renders.
  useEffect(() => {
    let cancelled = false
    getPublicVerification(token ?? '')
      .then((response) => {
        if (cancelled) return
        applySuccess(response)
      })
      .catch((requestError: unknown) => {
        if (cancelled) return
        applyError(requestError)
      })
    return () => {
      cancelled = true
    }
  }, [token, applySuccess, applyError])

  // Reflect the decision locally instead of reloading.
  //
  // The link is spent after a decision: the public endpoint answers 404 for
  // a used link, so reloading would replace the page with the not-found
  // block and throw away the outcome the client just got.
  const applyDecision = useCallback((response: PublicVerificationDecisionResponse) => {
    setOutcome(response.detail)
    setLink((current) => (current ? { ...current, estado: response.estado } : current))
  }, [])

  async function decide(action: 'aprobar' | 'rechazar') {
    if (!token) return
    setSubmitting(true)
    setError('')
    try {
      const response =
        action === 'aprobar'
          ? await approvePublicVerification(token)
          : await rejectPublicVerification(token)
      applyDecision(response)
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'No se pudo registrar tu respuesta.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  const actionable =
    loadState === 'ready' && link?.estado === 'PENDIENTE' && !outcome

  return (
    <div className="auth-shell verification-shell">
      <div className="auth-card verification-shell__card">
        <div className="auth-card__header">
          <span className="auth-card__eyebrow">Verificacion de cita</span>
          <h2>Confirma tu cita</h2>
        </div>

        {loadState === 'loading' ? (
          <p>Abriendo el enlace de verificacion...</p>
        ) : null}

        {loadState === 'not-found' ? (
          <div className="form-error" data-testid="verification-link-error">
            <p>{error || 'El enlace no existe o es invalido.'}</p>
            <p>
              Si ya lo usaste, no hace falta hacer nada. Si creés que es un
              error, contactá a la clinica.
            </p>
          </div>
        ) : null}

        {loadState === 'ready' && link ? (
          <div className="verification-shell__body" data-testid="verification-link-body">
            <div className="auth-highlight">
              <strong>Hola {link.cita.paciente || ''}</strong>
              <p>
                Cita <strong>{link.cita.codigo}</strong> · {link.cita.fechaHora}
              </p>
              <p>
                Procedimiento: <strong>{link.cita.procedimiento}</strong>
              </p>
              {link.cita.sucursal ? <p>Sucursal: {link.cita.sucursal}</p> : null}
            </div>

            {outcome ? (
              <p className="verification-shell__outcome" data-testid="verification-link-outcome">
                {outcome}
              </p>
            ) : null}

            {link.estado !== 'PENDIENTE' && !outcome ? (
              <p data-testid="verification-link-state">
                Estado del enlace: {STATE_LABELS[link.estado]}.{' '}
                {link.detail ?? 'Este enlace ya no esta disponible.'}
              </p>
            ) : null}

            {actionable ? (
              <div className="verification-shell__actions">
                <p>Confirmas que realizaste esta cita?</p>
                <button
                  className="button button--primary"
                  type="button"
                  disabled={submitting}
                  onClick={() => void decide('aprobar')}
                  data-testid="verification-approve"
                >
                  {submitting ? 'Enviando...' : 'Si, realize la cita'}
                </button>
                <button
                  className="button button--ghost"
                  type="button"
                  disabled={submitting}
                  onClick={() => void decide('rechazar')}
                  data-testid="verification-reject"
                >
                  No, no realize la cita
                </button>
              </div>
            ) : null}

            {error ? <div className="form-error">{error}</div> : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}
