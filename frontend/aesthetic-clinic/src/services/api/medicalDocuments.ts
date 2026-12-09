/**
 * Documents attached to a medical record.
 *
 * A ficha used to carry a single scanned file; now it carries several (the
 * signed consent, the analysis, the treatment plan). The rules live here so
 * the wizard and the API layer share one source of truth — and so the limits
 * can be tested without mounting React.
 */

import { API_BASE_URL } from './apiClient'

/** Maximum number of documents a medical record can carry. */
export const MAX_MEDICAL_DOCUMENTS = 5

/** Maximum size of a single document (5 MB). */
export const MAX_MEDICAL_DOCUMENT_BYTES = 5 * 1024 * 1024

/** Accepted formats (same list the backend enforces). */
export const ALLOWED_DOCUMENT_EXTENSIONS = ['.pdf', '.jpg', '.jpeg', '.png', '.webp']

export function isAllowedDocument(file: File): boolean {
  const name = (file.name || '').toLowerCase()
  return ALLOWED_DOCUMENT_EXTENSIONS.some((extension) => name.endsWith(extension))
}

function sameFile(left: File, right: File): boolean {
  return (
    left.name === right.name &&
    left.size === right.size &&
    left.lastModified === right.lastModified
  )
}

export type MergeDocumentsResult = {
  files: File[]
  error: string
}

/**
 * Add the files the professional just picked to the ones already selected.
 *
 * Picking the same file twice does not duplicate it, and the result never
 * exceeds the limits: the file that would break the limit is not added and
 * the reason comes back as an error for the form.
 */
export function mergeDocumentFiles(current: File[], incoming: File[]): MergeDocumentsResult {
  const files = [...current]

  for (const file of incoming) {
    if (files.some((existing) => sameFile(existing, file))) {
      continue
    }
    if (!isAllowedDocument(file)) {
      return {
        files: current,
        error: `"${file.name}" no es un formato permitido. Usa PDF o imagen (jpg, jpeg, png, webp).`,
      }
    }
    if (file.size > MAX_MEDICAL_DOCUMENT_BYTES) {
      return {
        files: current,
        error: `"${file.name}" supera el máximo de ${MAX_MEDICAL_DOCUMENT_BYTES / (1024 * 1024)} MB.`,
      }
    }
    if (files.length >= MAX_MEDICAL_DOCUMENTS) {
      return {
        files: current,
        error: `No se pueden adjuntar más de ${MAX_MEDICAL_DOCUMENTS} documentos a la ficha.`,
      }
    }
    files.push(file)
  }

  return { files, error: '' }
}

/**
 * Append every document to the form-data.
 *
 * The backend reads one file per ``documentos`` entry, so several documents
 * travel under the same key.
 */
export function appendMedicalDocuments(formData: FormData, documents: File[] = []): void {
  documents.forEach((file) => {
    if (file) {
      formData.append('documentos', file)
    }
  })
}

/**
 * Download the documents the wizard already stored in the draft.
 *
 * Saving the medical step replaces the draft's documents, so the files
 * that were uploaded earlier have to travel again — otherwise reopening
 * the wizard and saving it would drop them. The file travels through the
 * backend (the bucket does not serve cross-origin downloads), with the
 * same session the rest of the app uses. A document that cannot be
 * downloaded is skipped instead of breaking the wizard: the professional
 * can upload it again.
 */
export async function recoverDraftDocuments(
  documents: Array<{ id: number; name: string; url: string }> = [],
): Promise<File[]> {
  const files: File[] = []
  for (const document of documents) {
    try {
      const response = await fetch(
        `${API_BASE_URL}/api/admin/borradores/documentos/${document.id}/`,
        { credentials: 'include' },
      )
      if (!response.ok) {
        continue
      }
      const blob = await response.blob()
      files.push(new File([blob], document.name, { type: blob.type }))
    } catch {
      // Sin documento: el wizard sigue y el profesional puede volver a subirlo.
    }
  }
  return files
}
