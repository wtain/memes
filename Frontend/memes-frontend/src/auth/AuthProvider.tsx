import { useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import type { Role } from "../features/capabilities"
import { FeaturesContext } from "../features/useFeature"
import { UNAUTHORIZED_EVENT } from "./authFetch"
import { safeNext } from "./safeNext"
import { AuthContext, type AuthStatus, type AuthUser, type AuthValue } from "./useAuth"

const ROLES = new Set<string>(["anonymous", "user", "contributor", "admin"])
const LOCAL_ADMIN: AuthUser = { displayName: "Local admin", role: "admin" }

type State = { status: AuthStatus; user: AuthUser | null }

const base = () => import.meta.env.VITE_BACKEND_API_URL ?? ""

// One request at a time, so a StrictMode double mount asks once.
let inflight: Promise<State> | null = null

function loadMe(): Promise<State> {
  if (inflight) return inflight
  const p = (async (): Promise<State> => {
    try {
      // Plain fetch: a 401 here must not feed the unauthorized watcher.
      const response = await fetch(`${base()}/api/auth/me`, { headers: { Accept: "application/json" } })
      if (!response.ok) return { status: "unavailable", user: null }
      const body = await response.json()
      const u = body?.user
      if (u && typeof u.displayName === "string" && typeof u.role === "string" && ROLES.has(u.role)) {
        return { status: "signedIn", user: { displayName: u.displayName, role: u.role as Role } }
      }
      return { status: "anonymous", user: null }
    } catch {
      return { status: "unavailable", user: null }
    }
  })().finally(() => { inflight = null })
  inflight = p
  return p
}

/** A dev build is the local admin and never calls /api/auth/*. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const { stage, role, auth, reload } = useContext(FeaturesContext)
  const dev = stage !== "prod"
  const [state, setState] = useState<State>({ status: "loading", user: null })

  const refresh = useCallback(async () => {
    if (dev) return
    setState(await loadMe())
  }, [dev])

  // With guest access the app stays open when the session ends, so the capabilities of the old role (contribute,
  // upload, people) must be read again. Without it the gate leaves for the sign-in page.
  const onSessionEnded = useRef<() => void>(() => undefined)
  useEffect(() => {
    onSessionEnded.current = () => {
      if (auth?.guestAccess === true && role !== null && role !== "anonymous") reload()
    }
  })

  useEffect(() => {
    if (dev) return
    let cancelled = false
    loadMe().then(s => { if (!cancelled) setState(s) })
    const onUnauthorized = () => {
      setState({ status: "anonymous", user: null })
      loadMe().then(s => {
        if (cancelled) return
        setState(s)
        if (s.status === "anonymous") onSessionEnded.current()
      })
    }
    // A page restored from the back/forward cache (Back after sign out) shows stale signed-in state: reload it.
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload()
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    window.addEventListener("pageshow", onPageShow)
    return () => {
      cancelled = true
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
      window.removeEventListener("pageshow", onPageShow)
    }
  }, [dev])

  const signIn = useCallback((next?: string) => {
    window.location.href = `${base()}/api/auth/login/google?next=${encodeURIComponent(safeNext(next))}`
  }, [])

  const signOut = useCallback(async () => {
    try {
      await fetch(`${base()}/api/auth/logout`, { method: "POST" })
    } catch {
      // The sign-in page shows the real state.
    }
    window.location.replace("/signin")
  }, [])

  const value = useMemo<AuthValue>(() => {
    const current: State = dev ? { status: "signedIn", user: LOCAL_ADMIN } : state
    return { ...current, signIn, signOut, refresh }
  }, [dev, state, signIn, signOut, refresh])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
