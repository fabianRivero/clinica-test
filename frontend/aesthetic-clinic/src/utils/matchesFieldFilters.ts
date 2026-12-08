/**
 * Generic AND-tokenized filter helper for client-side list filtering.
 *
 * Semantics:
 *   - AND across fields: every non-empty field filter must match.
 *   - Within a field with `type: "tokenized"`: the value is split on whitespace
 *     and every token must appear as a case-insensitive substring of the
 *     target. This mirrors `AdminClientsPage.matchesTokens`.
 *   - Within a field with `type: "includes"`: the value must appear as a
 *     case-insensitive substring of the target. Use this for short IDs
 *     (e.g. `CLI-0007`) or formatted strings where tokenization is undesirable.
 *   - Within a field with `type: "exact"`: the value must equal the target,
 *     case-insensitively. Use this for `<select>` filters whose options are
 *     whole values ("Activo" / "Inactivo"), where a substring match would
 *     wrongly accept "Inactivo" for the filter "Activo".
 *   - Empty filter values are skipped (field is treated as inactive).
 *   - Empty target values fail any non-empty filter for that field.
 *
 * The target is read from `def.key`, not from the filter key: a filter may
 * be named differently from the row field it targets (the report pages'
 * "Nombre" targets the synthesized `fullName`, "Codigo" targets
 * `clienteCodigo`). Reading the filter key instead made those filters
 * compare against `undefined` and match nothing.
 */

export type FieldMatchType = 'tokenized' | 'includes' | 'exact'

export type FieldDef = {
  key: string
  type: FieldMatchType
}

export type FieldFilters = Record<string, string>

/**
 * Lowercase and strip diacritics so "maria lopez" matches "María López".
 * Search boxes are typed by hand: nobody remembers to press the accent key.
 */
function normalize(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .trim()
}

export function matchesFieldFilters<T extends Record<string, unknown>>(
  item: T,
  filters: FieldFilters,
  fieldsByKey: Record<string, FieldDef>,
): boolean {
  return Object.entries(filters).every(([key, raw]) => {
    const value = (raw ?? '').trim()
    if (!value) return true
    const def = fieldsByKey[key]
    if (!def) return true
    const target = normalize(String(item[def.key] ?? ''))
    const v = normalize(value)
    if (def.type === 'tokenized') {
      return v.split(/\s+/).every((token) => target.includes(token))
    }
    if (def.type === 'exact') {
      return target === v
    }
    return target.includes(v)
  })
}
