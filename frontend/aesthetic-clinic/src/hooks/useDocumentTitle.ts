/**
 * Keeps the browser tab title in sync with the route.
 *
 * The title used to be a static string for every page. It is now derived
 * from the path through `titleForPath`, so a tab says where you are.
 */

import { useEffect } from 'react'
import { useLocation } from 'react-router-dom'

import { APP_NAME, titleForPath } from '../app/pageTitles'

/** Set `document.title` from the current route. */
export function useDocumentTitle(): void {
  const { pathname } = useLocation()

  useEffect(() => {
    document.title = `${titleForPath(pathname)} · ${APP_NAME}`
  }, [pathname])
}
