/**
 * Helpers for the client verification link.
 *
 * Kept out of the component file so the React Fast Refresh rule stays
 * happy (a module that exports components may not also export plain
 * functions) and so the URL composition is unit-testable.
 */

/**
 * Build the link the admin copies.
 *
 * The backend returns a relative `path` plus an absolute `url` built from
 * the configured base URL. The link the admin actually hands out is
 * composed from the relative path and the origin the admin is running on,
 * so it always points at the deployment the admin is actually using (the
 * SPA and the API share the origin in dev, production and Netlify).
 */
export function buildVerificationLinkUrl(path: string): string {
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return `${origin}${path}`
}

/** Copy *text* to the clipboard, falling back to a hidden textarea. */
export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Fall through to the legacy path below.
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch {
    return false
  }
}
