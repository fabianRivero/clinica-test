/**
 * Stateless multi-input search grid.
 *
 * Renders N labeled fields inside a `form-grid` whose modifier class is
 * controlled by `gridClassName` (defaults to `form-grid--five` to match
 * `AdminClientsPage`). The component is fully controlled: the parent owns
 * `values` and merges updates via `onChange`.
 *
 * A field with `options` renders as a `<select>` instead of a search input,
 * so closed vocabularies ("Activo" / "Inactivo") are picked from a list
 * instead of typed — the empty option is the "no filter" state.
 *
 * Using a stable id derived from `field.key` keeps React happy across renders
 * and avoids `useId()` allocations inside the `.map`.
 */

import { useId } from 'react'

export type MultiFieldSearchOption = {
  value: string
  label: string
}

export type MultiFieldSearchField = {
  key: string
  label: string
  placeholder?: string
  /** When present, the field renders as a `<select>` with these options. */
  options?: ReadonlyArray<MultiFieldSearchOption>
}

type MultiFieldSearchProps = {
  fields: ReadonlyArray<MultiFieldSearchField>
  values: Record<string, string>
  onChange: (key: string, value: string) => void
  gridClassName?: string
}

export function MultiFieldSearch({
  fields,
  values,
  onChange,
  gridClassName = 'form-grid--five',
}: MultiFieldSearchProps) {
  const baseId = useId()
  return (
    <div className={`form-grid ${gridClassName}`}>
      {fields.map((field) => {
        const inputId = `${baseId}-${field.key}`
        if (field.options) {
          return (
            <label key={field.key} className="field" htmlFor={inputId}>
              <span>{field.label}</span>
              <select
                id={inputId}
                className="input"
                aria-label={field.label}
                value={values[field.key] ?? ''}
                onChange={(event) => onChange(field.key, event.target.value)}
              >
                {field.options.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          )
        }
        return (
          <label key={field.key} className="field" htmlFor={inputId}>
            <span>{field.label}</span>
            <input
              id={inputId}
              className="input"
              type="search"
              autoComplete="off"
              placeholder={field.placeholder}
              aria-label={field.label}
              value={values[field.key] ?? ''}
              onChange={(event) => onChange(field.key, event.target.value)}
            />
          </label>
        )
      })}
    </div>
  )
}
