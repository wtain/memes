import type { en } from "./en"

/** `other` is what Intl picks for fractions. */
type RuPlural = { one: string; few: string; many: string; other: string }

/** The same keys as en.ts, plural where it is plural: a missing or extra key or form fails `tsc -b`. */
export type RuCatalog = {
  [K in keyof typeof en]: (typeof en)[K] extends string ? string : RuPlural
}

export const ru: RuCatalog = {
  // common
  "common.memeCount": { one: "{count} мем", few: "{count} мема", many: "{count} мемов", other: "{count} мема" },

  // concepts
  "concepts.modalTitle": "Концепт: {name}",
}
