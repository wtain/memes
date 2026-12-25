import type { Lang } from "./language"
import { useI18n } from "./useI18n"

// The names of the languages are the same in both, so they are not catalog entries.
const OPTIONS: { lang: Lang; name: string }[] = [{ lang: "en", name: "EN" }, { lang: "ru", name: "RU" }]

/** `EN | RU`, the current one marked. Switching re-renders in place. */
export function LanguageSwitch() {
  const { lang, setLang, t } = useI18n()
  return (
    <div role="group" aria-label={t("language.label")} className="flex items-center gap-1.5">
      {OPTIONS.map((option, i) => (
        <span key={option.lang} className="flex items-center gap-1.5">
          {i > 0 && <span aria-hidden="true" className="text-gray-300">|</span>}
          <button
            type="button"
            aria-pressed={lang === option.lang}
            onClick={() => setLang(option.lang)}
            className={lang === option.lang ? "font-semibold text-blue-600" : "text-gray-600"}
          >
            {option.name}
          </button>
        </span>
      ))}
    </div>
  )
}
