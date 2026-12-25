export type Lang = "en" | "ru"

export const LANGUAGE_STORAGE_KEY = "ui.language"

/** A saved choice wins; otherwise Russian when the browser's first preferred language is Russian. */
export function detectLanguage(saved: string | null, browser: readonly string[]): Lang {
  if (saved === "en" || saved === "ru") return saved
  return browser[0]?.toLowerCase().startsWith("ru") ? "ru" : "en"
}

/** Storage that throws (blocked, full) counts as no choice. */
export function readSavedLanguage(): string | null {
  try {
    return localStorage.getItem(LANGUAGE_STORAGE_KEY)
  } catch {
    return null
  }
}

export function saveLanguage(lang: Lang): void {
  try {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, lang)
  } catch {
    // The choice then lasts until the page is reloaded.
  }
}
