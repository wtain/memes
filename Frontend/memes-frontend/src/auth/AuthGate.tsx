import { useContext, type ReactNode } from "react"
import { Navigate, useLocation } from "react-router-dom"
import { FeaturesContext } from "../features/useFeature"
import { safeNext } from "./safeNext"
import { Spinner } from "./Spinner"
import { UnreachableScreen } from "./UnreachableScreen"
import { useAuth } from "./useAuth"

/**
 * Prod builds only (a dev build is the local admin and never sees sign in): nothing of the app renders
 * until the capabilities and the caller are known. A signed-out visitor gets the app only with guest access.
 * /signin is routed outside this gate.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const { stage, status, auth, reload } = useContext(FeaturesContext)
  const { status: me, refresh } = useAuth()
  const { pathname, search } = useLocation()

  if (stage !== "prod") return <>{children}</>
  if (status === "loading") return <Spinner />

  const retry = () => {
    reload()
    void refresh()
  }
  if (status === "failed" || auth === null) return <UnreachableScreen onRetry={retry} />

  if (me === "loading") return <Spinner />
  if (me === "unavailable") return <UnreachableScreen onRetry={retry} />
  if (me === "anonymous" && auth.guestAccess !== true) {
    return <Navigate to={`/signin?next=${encodeURIComponent(safeNext(pathname + search))}`} replace />
  }
  return <>{children}</>
}
