import { useI18n } from "../i18n/useI18n"

/** A trend count. English shows the plain integer; other languages group it their way. */
export function useFormatCount(): (n: number) => string {
  const { lang, formatNumber } = useI18n()
  return n => (lang === "en" ? String(n) : formatNumber(n))
}
