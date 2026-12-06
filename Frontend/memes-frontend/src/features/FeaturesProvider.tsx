import { useContext, useEffect, useState, type ReactNode } from "react"
import { Navigate, useLocation } from "react-router-dom"
import { fetchCapabilities, type CapabilitiesSnapshot } from "./capabilities"
import { FeaturesContext } from "./useFeature"
import { buildStage, DEFAULT_ROUTE, featureForPath, isFeatureVisible, type Stage } from "./visibility"

type Props = {
  children: ReactNode
  /** Defaults to the build stage. */
  stage?: Stage
  /** Defaults to the backend call; tests inject one. Only used on a prod build. */
  loadCapabilities?: (signal: AbortSignal) => Promise<CapabilitiesSnapshot | null>
}

const defaultLoad = (signal: AbortSignal) =>
  fetchCapabilities(import.meta.env.VITE_BACKEND_API_URL, signal)

/**
 * Reads the capabilities at startup (prod builds only: a dev build shows everything, so the
 * call would change nothing) and again on reload(). While loading, or when it failed, capabilities
 * are null; `status` tells the two apart.
 */
export function FeaturesProvider({ children, stage = buildStage(), loadCapabilities = defaultLoad }: Props) {
  const [result, setResult] = useState<{ snapshot: CapabilitiesSnapshot | null; status: "loading" | "ready" | "failed" }>(
    { snapshot: null, status: stage === "prod" ? "loading" : "ready" },
  )
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (stage !== "prod") return
    const controller = new AbortController()
    loadCapabilities(controller.signal).then(
      snapshot => {
        if (!controller.signal.aborted) setResult({ snapshot, status: snapshot === null ? "failed" : "ready" })
      },
      () => { if (!controller.signal.aborted) setResult({ snapshot: null, status: "failed" }) },
    )
    return () => controller.abort()
  }, [stage, loadCapabilities, attempt])

  const reload = () => {
    setResult({ snapshot: null, status: stage === "prod" ? "loading" : "ready" })
    setAttempt(n => n + 1)
  }

  const { snapshot, status } = result
  return (
    <FeaturesContext.Provider
      value={{
        stage, capabilities: snapshot?.features ?? null, role: snapshot?.role ?? null,
        auth: snapshot?.auth ?? null, status, reload,
      }}
    >
      {children}
    </FeaturesContext.Provider>
  )
}

/** Layout-level guard: a hidden route goes to the default browse route, whatever the path under it. */
export function FeatureRouteGuard({ children }: { children: ReactNode }) {
  const { stage, capabilities } = useContext(FeaturesContext)
  const { pathname } = useLocation()
  const feature = featureForPath(pathname)
  if (feature !== null && !isFeatureVisible(feature, stage, capabilities)) {
    return <Navigate to={DEFAULT_ROUTE} replace />
  }
  return <>{children}</>
}
