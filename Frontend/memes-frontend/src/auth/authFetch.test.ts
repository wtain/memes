import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { authFetch, resetAuthFetchThrottle, UNAUTHORIZED_EVENT } from "./authFetch"

function mockFetch(status: number) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status })))
}

describe("authFetch", () => {
  let events: number
  const listener = () => { events++ }

  beforeEach(() => {
    events = 0
    resetAuthFetchThrottle()
    vi.stubEnv("VITE_STAGE", "prod")
    window.addEventListener(UNAUTHORIZED_EVENT, listener)
  })
  afterEach(() => {
    window.removeEventListener(UNAUTHORIZED_EVENT, listener)
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
  })

  it("dispatches once for two 401s within a second and returns the response", async () => {
    mockFetch(401)
    const r = await authFetch("/api/images")
    await authFetch("/api/images")
    expect(r.status).toBe(401)
    expect(events).toBe(1)
  })

  it("does not dispatch for a 500", async () => {
    mockFetch(500)
    await authFetch("/api/images")
    expect(events).toBe(0)
  })

  it("does not dispatch for a cross-origin 401", async () => {
    mockFetch(401)
    await authFetch("https://other.example/api/images")
    expect(events).toBe(0)
  })

  it("does not dispatch on a dev build", async () => {
    vi.stubEnv("VITE_STAGE", "dev")
    mockFetch(401)
    await authFetch("/api/images")
    expect(events).toBe(0)
  })
})
