import { en } from "./en"
import type { Lang } from "./language"
import { ru } from "./ru"

export type TextKey = keyof typeof en
export type TextParams = Record<string, string | number>

type Entry = string | ({ other: string } & Partial<Record<Intl.LDMLPluralRule, string>>)

const catalogs: Record<Lang, Record<TextKey, Entry>> = { en, ru }
const pluralRules: Record<Lang, Intl.PluralRules> = { en: new Intl.PluralRules("en"), ru: new Intl.PluralRules("ru") }

export function translate(lang: Lang, key: TextKey, params: TextParams = {}): string {
  const entry = catalogs[lang][key]
  const template = typeof entry === "string"
    ? entry
    : entry[pluralRules[lang].select(Number(params.count))] ?? entry.other
  // One pass with a replacer function: an inserted value is never read as a pattern or a placeholder.
  return template.replace(/\{(\w+)\}/g, (placeholder, name: string) =>
    Object.hasOwn(params, name) ? String(params[name]) : placeholder)
}
