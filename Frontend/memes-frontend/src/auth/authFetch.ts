import { buildStage } from "../features/visibility"

export const UNAUTHORIZED_EVENT = "memes:unauthorized"

let lastDispatch = 0

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === "string") return input
  if (input instanceof URL) return input.href
  return input.url
}

function isSameOriginApi(input: RequestInfo | URL): boolean {
  try {
    const url = new URL(urlOf(input), window.location.origin)
    return url.origin === window.location.origin && url.pathname.startsWith("/api/")
  } catch {
    return false
  }
}

/**
 * `fetch` that, on a 401 from a same-origin /api/ URL on a prod build, tells the auth state once
 * per second at most. The response is returned unchanged.
 */
export async function authFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const response = await fetch(input, init)
  if (response.status === 401 && buildStage() === "prod" && isSameOriginApi(input)) {
    const now = Date.now()
    if (now - lastDispatch >= 1000) {
      lastDispatch = now
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    }
  }
  return response
}

/** Test hook: forget the throttle. */
export function resetAuthFetchThrottle(): void {
  lastDispatch = 0
}
