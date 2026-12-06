import { useContext, type ReactNode } from "react"
import { Navigate, useLocation } from "react-router-dom"
import { FeaturesContext } from "../features/useFeature"
import { safeNext } from "./safeNext"
import { UnreachableScreen } from "./UnreachableScreen"
import { useAuth } from "./useAuth"

function Spinner() {
  return (
    <div role="status" aria-label="Loading" className="flex min-h-screen items-center justify-center">
      <div className="h-8 w-8 animate-spin rounded-full border-4 border-gray-300 border-t-gray-600" />
    </div>
  )
}

/**
 * Prod builds only (a dev build is the local admin and never sees sign in): nothing of the app renders
 * until the capabilities and the caller are known. /signin is routed outside this gate.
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
  if (auth.anonymousAccess === "browse") return <>{children}</>

  if (me === "loading") return <Spinner />
  if (me === "unavailable") return <UnreachableScreen onRetry={retry} />
  if (me === "anonymous") {
    return <Navigate to={`/signin?next=${encodeURIComponent(safeNext(pathname + search))}`} replace />
  }
  return <>{children}</>
}
