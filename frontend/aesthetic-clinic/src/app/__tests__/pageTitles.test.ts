/**
 * Tests for the page-title table.
 *
 * The SPA used to ship one static document title ("aesthetic-clinic") for
 * every route, so a browser tab never said where you were. Titles now come
 * from one table keyed by path; these tests pin the mapping so a route
 * rename cannot silently fall back to the generic title.
 */

import { describe, expect, it } from 'vitest'

import { APP_NAME, titleForPath } from '../pageTitles'

describe('titleForPath', () => {
  it('names the login page', () => {
    expect(titleForPath('/login')).toBe('Iniciar sesión')
  })

  it('names the public verification page', () => {
    expect(titleForPath('/verificacion/Bmc3jEQElw4EVbB2b5yunetkH3ra8D_NPspwEmA9XHQ')).toBe(
      'Verificación de cita',
    )
  })

  it('names the admin dashboard', () => {
    expect(titleForPath('/cms')).toBe('Panel de administración')
  })

  it('distinguishes the static catalog routes', () => {
    expect(titleForPath('/cms/catalogos/sectores')).toBe('Catálogo: sectores')
    expect(titleForPath('/cms/catalogos/maquinaria')).toBe('Catálogo: maquinaria')
  })

  it('prefers the static route over the parameterised one', () => {
    // `/cms/clientes/nuevo` is a literal path; `/cms/clientes/:clientId` is
    // the detail route. The literal one must win.
    expect(titleForPath('/cms/clientes/nuevo')).toBe('Convertir prospecto')
    expect(titleForPath('/cms/clientes/42')).toBe('Ficha del cliente')
    expect(titleForPath('/cms/clientes/42/reactivar')).toBe('Reactivar cliente')
  })

  it('names the worker and client areas', () => {
    expect(titleForPath('/trabajador/agenda')).toBe('Mi agenda')
    expect(titleForPath('/cliente/pagos/historial')).toBe('Historial de pagos')
  })

  it('ignores a trailing slash', () => {
    expect(titleForPath('/login/')).toBe('Iniciar sesión')
  })

  it('falls back to the app name for an unknown path', () => {
    expect(titleForPath('/no-existe')).toBe(APP_NAME)
  })
})
