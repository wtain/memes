// What a run recorded about itself (RunStatusResponse.stats): free-form and different per batch, so the table shows the
// flat counters and notes in a short line and the whole object in the cell's tooltip.

type Stats = Record<string, unknown> | null | undefined

const TITLE_MAX = 2000

function isFlat(v: unknown): v is string | number | boolean {
  return typeof v === "string" || typeof v === "number" || typeof v === "boolean"
}

/** "key: value, key: value" over the top-level numbers, strings and booleans (nested objects are left to the tooltip),
 *  cut to `max` characters; "" when the run recorded nothing. */
export function statsSummary(stats: Stats, max: number): string {
  if (!stats) return ""
  const text = Object.entries(stats)
    .filter(([, v]) => isFlat(v))
    .map(([k, v]) => `${k}: ${v}`)
    .join(", ")
  return text.length > max ? `${text.slice(0, max)}…` : text
}

/** The whole stats object, readable, for a tooltip; undefined when there is nothing to show. */
export function statsTitle(stats: Stats): string | undefined {
  if (!stats || Object.keys(stats).length === 0) return undefined
  const json = JSON.stringify(stats, null, 2)
  return json.length > TITLE_MAX ? `${json.slice(0, TITLE_MAX)}…` : json
}
