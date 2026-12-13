import type { CapabilitiesAuth, CapabilitiesFeatures, CapabilitiesResponse } from "../types/generated/all"

export type Role = "anonymous" | "user" | "contributor" | "admin"

export type CapabilitiesSnapshot = { features: CapabilitiesFeatures; role: Role; auth: CapabilitiesAuth }

const DEFAULT_AUTH: CapabilitiesAuth = { googleWebClientId: null, anonymousAccess: "browse" }

const ROLES: ReadonlySet<string> = new Set(["anonymous", "user", "contributor", "admin"])

/**
 * Reads GET /api/diagnostics/capabilities. Never throws: a network error, a non-2xx answer
 * (404 on an older backend) or an unusable body answers null.
 */
export async function fetchCapabilities(baseUrl: string, signal?: AbortSignal): Promise<CapabilitiesSnapshot | null> {
  try {
    const response = await fetch(`${baseUrl}/api/diagnostics/capabilities`, {
      headers: { Accept: "application/json" },
      signal,
    })
    if (!response.ok) return null
    const body = (await response.json()) as Partial<CapabilitiesResponse> | null
    const features = body?.features
    if (features === null || features === undefined || typeof features !== "object") return null
    const role: Role = typeof body?.role === "string" && ROLES.has(body.role) ? body.role : "anonymous"
    return { features, role, auth: body?.auth ?? DEFAULT_AUTH }
  } catch {
    return null
  }
}
