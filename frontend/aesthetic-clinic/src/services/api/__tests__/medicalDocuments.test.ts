/** Tests for the medical-record documents helper. */

import { describe, expect, it } from 'vitest'

import {
  MAX_MEDICAL_DOCUMENT_BYTES,
  MAX_MEDICAL_DOCUMENTS,
  appendMedicalDocuments,
  isAllowedDocument,
  mergeDocumentFiles,
} from '../medicalDocuments'

function fakeFile(name: string, size = 1024): File {
  const file = new File(['x'], name, { type: 'application/pdf' })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

describe('isAllowedDocument', () => {
  it('accepts the formats the backend accepts', () => {
    expect(isAllowedDocument(fakeFile('consentimiento.pdf'))).toBe(true)
    expect(isAllowedDocument(fakeFile('analisis.jpg'))).toBe(true)
    expect(isAllowedDocument(fakeFile('analisis.JPEG'))).toBe(true)
    expect(isAllowedDocument(fakeFile('foto.png'))).toBe(true)
    expect(isAllowedDocument(fakeFile('foto.webp'))).toBe(true)
  })

  it('rejects anything else', () => {
    expect(isAllowedDocument(fakeFile('hoja.xlsx'))).toBe(false)
    expect(isAllowedDocument(fakeFile('sin-extension'))).toBe(false)
  })
})

describe('mergeDocumentFiles', () => {
  it('adds the picked files to the ones already selected', () => {
    const first = fakeFile('consentimiento.pdf')
    const second = fakeFile('analisis.jpg')

    const result = mergeDocumentFiles([first], [second])

    expect(result.error).toBe('')
    expect(result.files).toHaveLength(2)
  })

  it('does not duplicate the same file', () => {
    const file = fakeFile('consentimiento.pdf')

    const result = mergeDocumentFiles([file], [file])

    expect(result.files).toHaveLength(1)
  })

  it('refuses a sixth document', () => {
    const current = Array.from({ length: MAX_MEDICAL_DOCUMENTS }, (_, index) =>
      fakeFile(`doc${index}.pdf`),
    )

    const result = mergeDocumentFiles(current, [fakeFile('extra.pdf')])

    expect(result.files).toHaveLength(MAX_MEDICAL_DOCUMENTS)
    expect(result.error).not.toBe('')
  })

  it('refuses a file that is too big', () => {
    const result = mergeDocumentFiles([], [
      fakeFile('grande.pdf', MAX_MEDICAL_DOCUMENT_BYTES + 1),
    ])

    expect(result.files).toHaveLength(0)
    expect(result.error).not.toBe('')
  })

  it('refuses a format that is not allowed', () => {
    const result = mergeDocumentFiles([], [fakeFile('hoja.xlsx')])

    expect(result.files).toHaveLength(0)
    expect(result.error).not.toBe('')
  })
})

describe('appendMedicalDocuments', () => {
  it('sends one entry per document under the same key', () => {
    const formData = new FormData()

    appendMedicalDocuments(formData, [fakeFile('a.pdf'), fakeFile('b.jpg')])

    expect(formData.getAll('documentos')).toHaveLength(2)
  })

  it('sends nothing when there are no documents', () => {
    const formData = new FormData()

    appendMedicalDocuments(formData, [])

    expect(formData.getAll('documentos')).toHaveLength(0)
  })
})
