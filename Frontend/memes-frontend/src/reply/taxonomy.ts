import type { Lang } from "../i18n/language"
import type { AxisName, TaxonomyResponse } from "./types"
import { DEFAULT_MAX_VALUES } from "./types"

type Axis = TaxonomyResponse["axes"][number]

export type PickerOption = { key: string; label: string; definition: string }

export function axisSpec(taxonomy: TaxonomyResponse | null, axis: string): Axis | undefined {
  return taxonomy?.axes.find((candidate) => candidate.name === axis)
}

export function maxValuesFor(taxonomy: TaxonomyResponse | null, axis: AxisName): number {
  return axisSpec(taxonomy, axis)?.maxValues ?? DEFAULT_MAX_VALUES[axis]
}

type Value = NonNullable<Axis["values"]>[number]

/** The label in `lang`, else the English one, else the key. */
function labelOfValue(value: Value, lang: Lang): string {
  return value.labels[lang] || value.labels.en || value.key
}

export function optionsFor(taxonomy: TaxonomyResponse | null, axis: AxisName, lang: Lang = "en"): PickerOption[] {
  return (axisSpec(taxonomy, axis)?.values ?? []).map((value) => ({
    key: value.key, label: labelOfValue(value, lang), definition: value.definition,
  }))
}

/** The label of a value, or its key while the vocabulary has not loaded (or the key is unknown). */
export function labelFor(taxonomy: TaxonomyResponse | null, axis: string, key: string, lang: Lang = "en"): string {
  const value = axisSpec(taxonomy, axis)?.values?.find((candidate) => candidate.key === key)
  return value ? labelOfValue(value, lang) : key
}
