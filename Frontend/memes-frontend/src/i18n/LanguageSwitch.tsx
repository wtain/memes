import { useEffect, useRef, useState } from "react"
import { useLocation } from "react-router-dom"
import type { Lang } from "./language"
import { useI18n } from "./useI18n"

// A language's flag and its own name are the same in both catalogs, so they are not catalog entries.
// Windows' emoji font has no flags: some browsers there show "GB" / "RU" instead, which is accepted.
const OPTIONS: Record<Lang, { flag: string; name: string }> = {
  en: { flag: "🇬🇧", name: "English" },
  ru: { flag: "🇷🇺", name: "Русский" },
}

type Props = {
  /** Where the menu opens: below the flag and leftwards for the right end of a screen, or above it and rightwards. */
  placement?: "below-end" | "above-start"
}

/** The current language's flag, which opens the list of languages. Switching re-renders in place. */
export function LanguageSwitch({ placement = "below-end" }: Props) {
  const { lang, setLang, t } = useI18n()
  const { pathname } = useLocation()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)

  // Any navigation closes the menu, and coming back does not reopen it.
  const [openPath, setOpenPath] = useState(pathname)
  if (openPath !== pathname) {
    setOpenPath(pathname)
    setOpen(false)
  }

  useEffect(() => {
    if (!open) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key !== "Escape") return
      // Only this menu closes, not a menu around it (the narrow header's).
      e.stopPropagation()
      setOpen(false)
      buttonRef.current?.focus()
    }
    function onMouseDown(e: MouseEvent) {
      if (rootRef.current !== null && !rootRef.current.contains(e.target as Node)) setOpen(false)
    }
    // On window in the capture phase: ahead of the Escape listeners that other menus put on document.
    window.addEventListener("keydown", onKeyDown, true)
    document.addEventListener("mousedown", onMouseDown)
    return () => {
      window.removeEventListener("keydown", onKeyDown, true)
      document.removeEventListener("mousedown", onMouseDown)
    }
  }, [open])

  function choose(next: Lang) {
    setLang(next)
    setOpen(false)
    buttonRef.current?.focus()
  }

  const current = OPTIONS[lang]
  return (
    <div ref={rootRef} role="group" aria-label={t("language.label")} className="relative inline-flex">
      {/* On touch the button is 44px, and the negative margin keeps the header as tall as its text. */}
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={current.name}
        title={current.name}
        onClick={() => setOpen(o => !o)}
        className="flex h-6 min-w-8 cursor-pointer items-center justify-center text-lg pointer-coarse:-my-2.5 pointer-coarse:size-11"
      >
        <span aria-hidden="true">{current.flag}</span>
      </button>
      {open && (
        <ul
          role="menu"
          aria-label={t("language.label")}
          className={`absolute z-10 min-w-36 rounded-md border bg-white py-1 shadow-lg ${
            placement === "below-end" ? "right-0 top-full mt-2" : "bottom-full left-0 mb-2"
          }`}
        >
          {(Object.keys(OPTIONS) as Lang[]).map(option => (
            <li key={option} role="none">
              <button
                type="button"
                role="menuitemradio"
                aria-checked={option === lang}
                title={OPTIONS[option].name}
                onClick={() => choose(option)}
                className={`flex w-full cursor-pointer items-center gap-2 whitespace-nowrap px-4 py-2 text-left hover:bg-gray-100 pointer-coarse:min-h-11 ${
                  option === lang ? "font-semibold text-blue-600" : "text-gray-700"
                }`}
              >
                <span aria-hidden="true">{OPTIONS[option].flag}</span>
                <span lang={option}>{OPTIONS[option].name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
