import { useContext, useEffect, useRef, useState } from "react"
import { Outlet, NavLink, matchPath, useLocation, useNavigate } from "react-router-dom"
import { AccountMenu } from "../auth/AccountMenu"
import { useIsGuest } from "../auth/useIsGuest"
import { FeatureRouteGuard } from "../features/FeaturesProvider"
import { FeaturesContext, useFeatureCheck } from "../features/useFeature"
import type { Feature, Stage } from "../features/visibility"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import type { TextKey } from "../i18n/translate"
import { useI18n } from "../i18n/useI18n"
import { sendPageview } from "../telemetry/pageview"

// handleListNavClick below is wired up on the NavLinks marked `list` in MENU -- /explore,
// /untagged, /duplicates, /no-ocr, /flagged, /search, /recommendations -- the pages backed by
// MemesList/MemesDuplicatesList's windowed infinite scroll. React Router doesn't navigate (or
// remount anything) when you click a NavLink to the route you're already on, so without this,
// scroll position/pagination state on these pages was otherwise unreachable except via a full
// page refresh.

/** A catalog key, or the fixed English of a contributor or admin control, which is not translated. */
type Label = { key: TextKey } | { english: string }
type MenuLink = { to: string; label: Label; end?: boolean; list?: boolean; feature?: Feature; prodOnly?: boolean }
type MenuEntry = MenuLink | "separator"
type MenuGroup = { id: string; label: Label; entries: MenuEntry[]; feature?: Feature }

const MENU: MenuGroup[] = [
  {
    id: "find",
    label: { key: "nav.find" },
    entries: [
      { to: "/search", label: { key: "nav.search" }, list: true },
      { to: "/reply", label: { key: "nav.reply" }, feature: "reply" },
      { to: "/recommendations", label: { key: "nav.recommendations" }, list: true },
      { to: "/explore", label: { key: "nav.explore" }, list: true },
      "separator",
      { to: "/trends", label: { key: "nav.trends" }, feature: "trends" },
      { to: "/trending-memes", label: { key: "nav.trendingMemes" } },
    ],
  },
  {
    id: "library",
    label: { key: "nav.library" },
    entries: [
      { to: "/upload", label: { english: "Upload" }, feature: "upload" },
      { to: "/concepts", label: { key: "nav.concepts" }, feature: "concepts" },
      { to: "/my-suggestions", label: { english: "My suggestions" }, feature: "contribute", prodOnly: true },
      { to: "/statistics", label: { key: "nav.statistics" }, feature: "statistics" },
    ],
  },
  {
    id: "cleanup",
    label: { english: "Cleanup" },
    feature: "cleanup",
    entries: [
      { to: "/untagged", label: { english: "Untagged" }, list: true },
      { to: "/no-ocr", label: { english: "No OCR" }, list: true },
      { to: "/flagged", label: { english: "Flagged" }, list: true },
      { to: "/duplicates", label: { english: "Duplicates" }, list: true },
      { to: "/ingestion", label: { english: "Ingestion" } },
    ],
  },
  {
    id: "admin",
    label: { english: "Admin" },
    // No group-level feature: People is shown on prod while the rest of the group is dev-only, and a group with no visible entry is dropped.
    entries: [
      { to: "/admin", label: { english: "Batches" }, end: true, feature: "admin" },
      { to: "/admin/profiles", label: { english: "Profiles" }, feature: "admin" },
      { to: "/admin/recut", label: { english: "Recut" }, feature: "admin" },
      { to: "/admin/comics", label: { english: "Comics" }, feature: "admin" },
      { to: "/admin/concepts", label: { english: "Concept looks" }, feature: "admin" },
      { to: "/admin/discovery", label: { english: "Discovery" }, feature: "admin" },
      { to: "/admin/people", label: { english: "People" }, feature: "people" },
      { to: "/admin/hidden", label: { english: "Hidden" }, feature: "hiddenMemes" },
      { to: "/admin/contributions", label: { english: "Contributions" }, feature: "admin" },
    ],
  },
]

function isLink(entry: MenuEntry): entry is MenuLink {
  return entry !== "separator"
}

/** The menu a stage shows: hidden entries and groups dropped, no leading, trailing or doubled separators. */
function visibleMenu(isVisible: (feature: Feature) => boolean, stage: Stage): MenuGroup[] {
  const groups: MenuGroup[] = []
  for (const group of MENU) {
    if (group.feature !== undefined && !isVisible(group.feature)) continue
    const entries: MenuEntry[] = []
    for (const entry of group.entries) {
      if (isLink(entry)) {
        if (entry.prodOnly === true && stage !== "prod") continue
        if (entry.feature === undefined || isVisible(entry.feature)) entries.push(entry)
      } else if (entries.length > 0 && entries[entries.length - 1] !== "separator") {
        entries.push(entry)
      }
    }
    if (entries[entries.length - 1] === "separator") entries.pop()
    if (entries.length > 0) groups.push({ ...group, entries })
  }
  return groups
}

export default function AppLayout() {
  const location = useLocation()
  const isVisible = useFeatureCheck()
  const { t } = useI18n()
  const text = (label: Label) => ("key" in label ? t(label.key) : label.english)
  const { stage } = useContext(FeaturesContext)
  const isGuest = useIsGuest()
  const menu = visibleMenu(isVisible, stage)
  const navigate = useNavigate()
  // Bumped on a re-click of the already-active nav link; combined with pathname into the
  // Outlet's key below to force that one page to remount (never included in the key on its own --
  // see the key expression -- so it can't cause a remount on any other page's normal navigation).
  const [resetNonce, setResetNonce] = useState(0)
  // The open menu is remembered together with the page it was opened on, so any navigation
  // (a link, the back button) closes it without an effect.
  const [opened, setOpened] = useState<{ group: string; path: string } | null>(null)
  const openGroup = opened !== null && opened.path === location.pathname ? opened.group : null
  const navRef = useRef<HTMLElement>(null)
  // One beacon per navigation: a StrictMode double mount re-runs the effect but keeps the ref.
  const lastReported = useRef<string | null>(null)

  useEffect(() => {
    if (lastReported.current === location.pathname) return
    lastReported.current = location.pathname
    sendPageview(location.pathname)
  }, [location.pathname])

  useEffect(() => {
    if (openGroup === null) return
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setOpened(null)
    }
    function onMouseDown(e: MouseEvent) {
      if (navRef.current !== null && !navRef.current.contains(e.target as Node)) setOpened(null)
    }
    document.addEventListener("keydown", onKeyDown)
    document.addEventListener("mousedown", onMouseDown)
    return () => {
      document.removeEventListener("keydown", onKeyDown)
      document.removeEventListener("mousedown", onMouseDown)
    }
  }, [openGroup])

  function handleListNavClick(path: string) {
    return (e: React.MouseEvent<HTMLAnchorElement>) => {
      setOpened(null)
      if (location.pathname !== path) return
      e.preventDefault()
      setResetNonce(n => n + 1)
      navigate(path, { replace: true })
    }
  }

  function isCurrent(link: MenuLink) {
    return matchPath({ path: link.to, end: link.end ?? false }, location.pathname) !== null
  }

  return (
    <div className="min-h-screen bg-gray-100 text-gray-900">
      <header className="border-b bg-white sticky top-0 z-50">
        <nav ref={navRef} aria-label={t("nav.label")} className="mx-auto max-w-6xl px-4 py-3 flex flex-wrap gap-x-6 gap-y-2">
          <NavLink
            to="/"
            end
            onClick={() => setOpened(null)}
            className={({ isActive }) => (isActive ? "font-semibold text-blue-600" : "text-gray-600")}
          >
            {t("nav.home")}
          </NavLink>
          {menu.map((group) => {
            const open = openGroup === group.id
            const active = group.entries.some((entry) => isLink(entry) && isCurrent(entry))
            return (
              <div key={group.id} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={open}
                  data-active={active ? "true" : undefined}
                  onClick={() => setOpened(open ? null : { group: group.id, path: location.pathname })}
                  className={`flex items-center gap-1 ${active ? "font-semibold text-blue-600" : "text-gray-600"}`}
                >
                  {text(group.label)}
                  <span aria-hidden="true" className="text-xs">▾</span>
                </button>
                {open && (
                  <ul
                    role="menu"
                    aria-label={text(group.label)}
                    className="absolute left-0 top-full mt-2 min-w-44 rounded-md border bg-white py-1 shadow-lg"
                  >
                    {group.entries.map((entry, i) =>
                      isLink(entry) ? (
                        <li key={entry.to} role="none">
                          <NavLink
                            to={entry.to}
                            end={entry.end}
                            role="menuitem"
                            onClick={entry.list ? handleListNavClick(entry.to) : () => setOpened(null)}
                            className={({ isActive }) =>
                              `block px-4 py-2 hover:bg-gray-100 ${isActive ? "font-semibold text-blue-600" : "text-gray-700"}`
                            }
                          >
                            {text(entry.label)}
                          </NavLink>
                        </li>
                      ) : (
                        <li key={`sep-${i}`} role="separator" className="my-1 border-t" />
                      ),
                    )}
                  </ul>
                )}
              </div>
            )
          })}
          <div className="ml-auto flex flex-wrap items-center justify-end gap-x-4 gap-y-2">
            <LanguageSwitch />
            {/* In the header, not a footer: an endless list never lets a footer be reached. */}
            {isGuest && (
              <NavLink to="/about" className="whitespace-nowrap text-gray-600">{t("about.title")}</NavLink>
            )}
            <AccountMenu />
          </div>
        </nav>
      </header>

      {/* The ingestion review page is a side-by-side image comparison tool -- it breaks out of
          the app's reading-width cap to use the whole viewport. */}
      <main className={location.pathname === "/ingestion" ? "px-4 py-6" : "mx-auto max-w-6xl px-4 py-6"}>
        {/* location.search is deliberately excluded from this key -- the duplicates page updates
            its ?cursor= URL param on every debounced scroll tick, and including search here would
            remount the page (destroying the very scroll state we're tracking) on every one of
            those ticks instead of only on an explicit re-click. */}
        <FeatureRouteGuard>
          <Outlet key={`${location.pathname}:${resetNonce}`} />
        </FeatureRouteGuard>
      </main>
    </div>
  )
}
