/** Tests for the medical-record documents helper. */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { __resetSignedUrlCacheForTests } from '../../media'
import {
  MAX_MEDICAL_DOCUMENT_BYTES,
  MAX_MEDICAL_DOCUMENTS,
  appendMedicalDocuments,
  isAllowedDocument,
  mergeDocumentFiles,
  recoverDraftDocuments,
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

describe('recoverDraftDocuments', () => {
  const originalFetch = global.fetch

  beforeEach(() => {
    __resetSignedUrlCacheForTests()
  })

  afterEach(() => {
    global.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('downloads the documents the draft already holds', async () => {
    global.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/media/signed-url/')) {
        return new Response(
          JSON.stringify({
            url: 'https://bucket.example/fichas/a.pdf',
            expires_at: '2026-12-09T15:15:00Z',
            ttl_seconds: 900,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('%PDF-1.4', { status: 200 })
    }) as unknown as typeof fetch

    const files = await recoverDraftDocuments([
      { name: 'consentimiento.pdf', url: 'fichas_clinicas/a.pdf' },
    ])

    expect(files).toHaveLength(1)
    expect(files[0].name).toBe('consentimiento.pdf')
    expect(files[0].size).toBe(8)
  })

  it('skips a document that cannot be downloaded', async () => {
    global.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/media/signed-url/')) {
        return new Response(
          JSON.stringify({
            url: 'https://bucket.example/fichas/a.pdf',
            expires_at: '2026-12-09T15:15:00Z',
            ttl_seconds: 900,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('nope', { status: 404 })
    }) as unknown as typeof fetch

    const files = await recoverDraftDocuments([
      { name: 'consentimiento.pdf', url: 'fichas_clinicas/a.pdf' },
    ])

    expect(files).toHaveLength(0)
  })
})
