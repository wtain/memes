import { useCallback, useEffect, useState, type ReactNode } from "react"
import { detectLanguage, readSavedLanguage, saveLanguage, type Lang } from "./language"
import { I18nContext } from "./useI18n"

type Props = {
  children: ReactNode
  /** Defaults to the saved choice, then the browser's language. */
  initialLang?: Lang
}

export function I18nProvider({ children, initialLang }: Props) {
  const [lang, setCurrent] = useState<Lang>(
    () => initialLang ?? detectLanguage(readSavedLanguage(), navigator.languages),
  )

  useEffect(() => {
    document.documentElement.lang = lang
  }, [lang])

  // Only an explicit choice is saved, so a first visit keeps following the browser.
  const setLang = useCallback((next: Lang) => {
    setCurrent(next)
    saveLanguage(next)
  }, [])

  return <I18nContext.Provider value={{ lang, setLang }}>{children}</I18nContext.Provider>
}
