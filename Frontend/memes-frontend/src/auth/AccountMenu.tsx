import { useContext, useEffect, useRef, useState } from "react"
import { Link, useLocation } from "react-router-dom"
import type { Role } from "../features/capabilities"
import { FeaturesContext } from "../features/useFeature"
import type { TextKey } from "../i18n/translate"
import { useI18n } from "../i18n/useI18n"
import { useAuth } from "./useAuth"

const ROLE_LABEL: Record<Role, TextKey> = { anonymous: "role.anonymous", user: "role.user", contributor: "role.contributor", admin: "role.admin" }

/** Next to the language switch at the right end of the main nav: who is signed in, and Sign out. Nothing on a dev build (the caller is the local admin). */
export function AccountMenu({ compact = false }: { compact?: boolean }) {
  const { stage, auth: authCaps } = useContext(FeaturesContext)
  const { status, user, signOut } = useAuth()
  const location = useLocation()
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false)
        buttonRef.current?.focus()
      }
    }
    function onMouseDown(e: MouseEvent) {
      if (rootRef.current !== null && !rootRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener("keydown", onKeyDown)
    document.addEventListener("mousedown", onMouseDown)
    return () => {
      document.removeEventListener("keydown", onKeyDown)
      document.removeEventListener("mousedown", onMouseDown)
    }
  }, [open])

  if (stage !== "prod") return null

  const roleBadge = (role: Role) => (
    <span className="rounded border px-1.5 text-xs text-gray-600">{t(ROLE_LABEL[role])}</span>
  )

  if (status === "signedIn" && user !== null) {
    return (
      <div ref={rootRef} className="relative">
        <button
          ref={buttonRef}
          type="button"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen(o => !o)}
          aria-label={compact ? user.displayName : undefined}
          className={compact
            ? "flex size-8 items-center justify-center rounded-full border bg-gray-100 font-semibold text-gray-700"
            : "flex items-center gap-2 text-gray-700"}
        >
          {compact ? (
            // Array.from, not [0]: a first letter outside the basic plane is two code units.
            <span aria-hidden="true">{Array.from(user.displayName.trim())[0]?.toUpperCase()}</span>
          ) : (
            <>
              <span className="max-w-32 truncate" title={user.displayName}>{user.displayName}</span>
              {roleBadge(user.role)}
              <span aria-hidden="true" className="text-xs">▾</span>
            </>
          )}
        </button>
        {open && (
          <ul role="menu" aria-label={t("account.label")} className="absolute right-0 top-full mt-2 min-w-36 rounded-md border bg-white py-1 shadow-lg">
            {compact && (
              <li role="presentation" className="border-b px-4 py-2">
                <p className="max-w-56 break-words text-gray-900">{user.displayName}</p>
                {roleBadge(user.role)}
              </li>
            )}
            <li role="none">
              <button
                type="button"
                role="menuitem"
                data-testid="signout"
                onClick={() => { setOpen(false); void signOut() }}
                className="block w-full px-4 py-2 text-left text-gray-700 hover:bg-gray-100"
              >
                {t("account.signOut")}
              </button>
            </li>
          </ul>
        )}
      </div>
    )
  }

  if (status === "anonymous" && authCaps?.guestAccess === true) {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Link to={`/signin?next=${next}`} className="whitespace-nowrap text-blue-600">{t("account.signIn")}</Link>
  }
  return null
}
