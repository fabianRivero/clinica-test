/**
 * Tests for the shared client-side filter helper.
 *
 * The helper used to read the target value from the *filter* key instead of
 * the *field* key, so any filter whose field key differed from its filter
 * key (the report pages' "Nombre" -> `fullName`, "Codigo" -> `clienteCodigo`)
 * always compared against `undefined` and matched nothing. These tests pin
 * the lookup and the exact-match semantics a `<select>` needs.
 */

import { describe, expect, it } from 'vitest'

import { matchesFieldFilters, type FieldDef } from '../matchesFieldFilters'

const FILTERS = {
  name: 'maria lopez',
  ci: '1234567',
  status: 'Activo',
  codigo: 'CLI-0007',
}

const FIELDS: Record<string, FieldDef> = {
  name: { key: 'fullName', type: 'tokenized' },
  ci: { key: 'ci', type: 'includes' },
  status: { key: 'status', type: 'exact' },
  codigo: { key: 'clienteCodigo', type: 'includes' },
}

const ROW = {
  fullName: 'María López',
  ci: '1234567',
  status: 'Activo',
  clienteCodigo: 'CLI-0007',
}

describe('matchesFieldFilters', () => {
  it('matches the synthesized full name (filter key differs from field key)', () => {
    expect(matchesFieldFilters(ROW, FILTERS, FIELDS)).toBe(true)
  })

  it('matches when only the name filter is set', () => {
    expect(
      matchesFieldFilters(ROW, { name: 'lopez' }, { name: FIELDS.name }),
    ).toBe(true)
  })

  it('rejects a name that is not present', () => {
    expect(
      matchesFieldFilters(ROW, { name: 'juan' }, { name: FIELDS.name }),
    ).toBe(false)
  })

  it('matches the client code through its own field key', () => {
    expect(
      matchesFieldFilters(ROW, { codigo: 'CLI-0007' }, { codigo: FIELDS.codigo }),
    ).toBe(true)
  })

  it('compares the status exactly, so "Activo" does not match "Inactivo"', () => {
    expect(
      matchesFieldFilters(ROW, { status: 'Activo' }, { status: FIELDS.status }),
    ).toBe(true)

    const inactivo = { ...ROW, status: 'Inactivo' }
    expect(
      matchesFieldFilters(inactivo, { status: 'Activo' }, { status: FIELDS.status }),
    ).toBe(false)
    expect(
      matchesFieldFilters(inactivo, { status: 'Inactivo' }, { status: FIELDS.status }),
    ).toBe(true)
  })

  it('ignores empty filter values', () => {
    expect(
      matchesFieldFilters(ROW, { name: '', ci: '   ' }, FIELDS),
    ).toBe(true)
  })

  it('keeps the AND semantics across fields', () => {
    expect(
      matchesFieldFilters(ROW, { name: 'maria', status: 'Inactivo' }, FIELDS),
    ).toBe(false)
  })

  it('matches tokenized values across the whole target', () => {
    expect(
      matchesFieldFilters(ROW, { name: 'maria lopez' }, { name: FIELDS.name }),
    ).toBe(true)
    expect(
      matchesFieldFilters(ROW, { name: 'maria rodriguez' }, { name: FIELDS.name }),
    ).toBe(false)
  })

  it('keeps the includes semantics for short codes', () => {
    expect(
      matchesFieldFilters(ROW, { codigo: '0007' }, { codigo: FIELDS.codigo }),
    ).toBe(true)
  })
})
