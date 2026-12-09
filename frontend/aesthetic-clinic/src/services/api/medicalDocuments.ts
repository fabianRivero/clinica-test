/**
 * Documents attached to a medical record.
 *
 * A ficha used to carry a single scanned file; now it carries several (the
 * signed consent, the analysis, the treatment plan). The rules live here so
 * the wizard and the API layer share one source of truth — and so the limits
 * can be tested without mounting React.
 */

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
