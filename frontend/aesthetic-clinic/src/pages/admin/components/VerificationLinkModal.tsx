import { useEffect, useState } from 'react'

import {
  createAdminVerificationLink,
  getAdminVerificationLink,
} from '../../../services/api/admin'
import type { VerificationLink, VerificationLinkState } from '../../../types/verification'
import { buildVerificationLinkUrl, copyToClipboard } from '../../../utils/verificationLink'

const STATE_LABELS: Record<VerificationLinkState, string> = {
  PENDIENTE: 'Pendiente',
  APROBADO: 'Confirmado por el cliente',
  RECHAZADO: 'Rechazado por el cliente',
  REVOCADO: 'Revocado',
  EXPIRADO: 'Expirado',
}

interface VerificationLinkModalProps {
  isOpen: boolean
  onClose: () => void
  /** Appointment the link belongs to. Pass `null` to render nothing. */
  appointmentId: number | null
  /** Human label of the appointment, shown in the modal header. */
  appointmentLabel?: string
}

/**
 * Admin modal for the client verification link.
 *
 * Lets the admin generate (or regenerate) the single-use link of an
 * appointment that is pending verification, copy it, and see what the
 * client decided with it.
 */
export function VerificationLinkModal({
  isOpen,
  onClose,
  appointmentId,
  appointmentLabel,
}: VerificationLinkModalProps) {
  const [enlace, setEnlace] = useState<VerificationLink | null>(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (!isOpen || appointmentId === null) return
    let cancelled = false
    getAdminVerificationLink(appointmentId)
      .then((response) => {
        if (cancelled) return
        setEnlace(response.enlace)
        setLoading(false)
        setError('')
        setNotice('')
      })
      .catch((requestError: unknown) => {
        if (cancelled) return
        setEnlace(null)
        setLoading(false)
        setError(
          requestError instanceof Error
            ? requestError.message
            : 'No se pudo consultar el link de verificacion.',
        )
      })
    return () => {
      cancelled = true
    }
  }, [isOpen, appointmentId])

  async function handleGenerate() {
    if (appointmentId === null) return
    setGenerating(true)
    setError('')
    setNotice('')
    try {
      const response = await createAdminVerificationLink(appointmentId)
      setEnlace(response.enlace)
      setNotice(
        'Link generado. Copialo y compartelo con el cliente (WhatsApp, SMS o email).',
      )
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : 'No se pudo generar el link de verificacion.',
      )
    } finally {
      setGenerating(false)
    }
  }

  async function handleCopy() {
    if (!enlace) return
    const url = buildVerificationLinkUrl(enlace.path)
    const copied = await copyToClipboard(url)
    setNotice(
      copied
        ? 'Link copiado. Pegalo en el chat con el cliente.'
        : `No se pudo copiar automaticamente. Copia manual: ${url}`,
    )
  }

  if (!isOpen || appointmentId === null) return null

  const linkUrl = enlace ? buildVerificationLinkUrl(enlace.path) : ''

  return (
    <div className="booking-modal-overlay" onClick={onClose}>
      <div
        className="booking-modal-content"
        onClick={(event) => event.stopPropagation()}
        data-testid="verification-link-modal"
      >
        <header className="booking-modal-header">
          <h2>Link de verificacion</h2>
          <button type="button" className="booking-modal-close" onClick={onClose}>
            ✕
          </button>
        </header>
        <div className="booking-modal-body">
          <div className="_panel-card _mb-md">
            <p>
              <strong>Cita:</strong> {appointmentLabel ?? `#${appointmentId}`}
            </p>
            <p>
              <strong>Estado del enlace:</strong>{' '}
              {enlace ? STATE_LABELS[enlace.estado] : 'Sin enlace generado'}
            </p>
            {enlace?.expiraEn ? (
              <p>
                <strong>Expira:</strong>{' '}
                {new Date(enlace.expiraEn).toLocaleString()}
              </p>
            ) : null}
            {enlace?.usadoEn ? (
              <p>
                <strong>Usado:</strong>{' '}
                {new Date(enlace.usadoEn).toLocaleString()}
              </p>
            ) : null}
            {enlace?.creadoPor ? (
              <p>
                <strong>Generado por:</strong> {enlace.creadoPor}
              </p>
            ) : null}
            {enlace?.motivo ? (
              <p>
                <strong>Motivo:</strong> {enlace.motivo}
              </p>
            ) : null}
          </div>

          {enlace ? (
            <div className="_panel-card _mb-md">
              <p>
                <strong>Enlace para el cliente:</strong>
              </p>
              <code className="verification-link-modal__url" data-testid="verification-link-url">
                {linkUrl}
              </code>
              <div className="form-actions">
                <button
                  className="button button--primary button--compact"
                  type="button"
                  onClick={() => void handleCopy()}
                  data-testid="verification-link-copy"
                >
                  Copiar link
                </button>
              </div>
            </div>
          ) : null}

          {loading ? <p>Consultando el enlace...</p> : null}
          {error ? <div className="form-error">{error}</div> : null}
          {notice ? <p data-testid="verification-link-notice">{notice}</p> : null}

          <div className="form-actions">
            <button
              className="button button--primary"
              type="button"
              disabled={generating}
              onClick={() => void handleGenerate()}
              data-testid="verification-link-generate"
            >
              {generating
                ? 'Generando...'
                : enlace?.estado === 'PENDIENTE'
                  ? 'Generar un link nuevo'
                  : 'Generar link de verificacion'}
            </button>
          </div>
          <p>
            El link es de un solo uso: cuando el cliente lo apruebe o lo
            rechace deja de servir. Si generas uno nuevo, el anterior queda
            revocado.
          </p>
        </div>
      </div>
    </div>
  )
}
