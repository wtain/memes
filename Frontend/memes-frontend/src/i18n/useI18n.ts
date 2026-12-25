import { createContext, useContext } from "react"
import type { Lang } from "./language"
import { translate, type TextKey, type TextParams } from "./translate"

export type I18nValue = {
  lang: Lang
  setLang(lang: Lang): void
}

// Without a provider (unit tests of single components) the language is English.
export const I18nContext = createContext<I18nValue>({ lang: "en", setLang: () => undefined })

const LOCALES: Record<Lang, string> = { en: "en-US", ru: "ru-RU" }

function helpersFor(lang: Lang) {
  const locale = LOCALES[lang]
  return {
    t: (key: TextKey, params?: TextParams) => translate(lang, key, params),
    formatNumber: (n: number, options?: Intl.NumberFormatOptions) => new Intl.NumberFormat(locale, options).format(n),
    // Intl throws on an invalid date; show "Invalid Date" as toLocaleDateString does.
    formatDate: (d: Date, options?: Intl.DateTimeFormatOptions) =>
      Number.isNaN(d.getTime()) ? String(d) : new Intl.DateTimeFormat(locale, options).format(d),
  }
}

// One set per language, so each function keeps its identity until the language changes.
const helpers: Record<Lang, ReturnType<typeof helpersFor>> = { en: helpersFor("en"), ru: helpersFor("ru") }

/** Read text through this during render, never at module level: it changes with the language. */
export function useI18n() {
  const { lang, setLang } = useContext(I18nContext)
  return { lang, setLang, ...helpers[lang] }
}
