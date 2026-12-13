import { act, render, screen, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { FeaturesContext } from "../features/useFeature"
import type { Stage } from "../features/visibility"
import { UNAUTHORIZED_EVENT } from "./authFetch"
import { AuthProvider } from "./AuthProvider"
import { useAuth } from "./useAuth"

function Probe() {
  const { status, user } = useAuth()
  return <div data-testid="s">{status}:{user ? `${user.displayName}/${user.role}` : "-"}</div>
}

function renderAuth(stage: Stage, strict = false) {
  const tree = (
    <FeaturesContext.Provider value={{ stage, capabilities: null, role: null, auth: null, status: "ready", reload: () => undefined }}>
      <AuthProvider><Probe /></AuthProvider>
    </FeaturesContext.Provider>
  )
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree)
}

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

describe("AuthProvider", () => {
  let fetchMock: ReturnType<typeof vi.fn>
  beforeEach(() => {
    fetchMock = vi.fn()
    vi.stubGlobal("fetch", fetchMock)
  })
  afterEach(() => vi.unstubAllGlobals())

  it("signed in", async () => {
    fetchMock.mockResolvedValue(json(200, { user: { displayName: "Ann", role: "user" } }))
    renderAuth("prod")
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("signedIn:Ann/user"))
  })

  it("anonymous", async () => {
    fetchMock.mockResolvedValue(json(200, { user: null }))
    renderAuth("prod")
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("anonymous:-"))
  })

  it("unauthorized event sets anonymous and refetches me once", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { user: { displayName: "Ann", role: "user" } }))
    renderAuth("prod")
    await waitFor(() => expect(screen.getByTestId("s").textContent).toContain("signedIn"))
    fetchMock.mockResolvedValueOnce(json(200, { user: null }))
    await act(async () => { window.dispatchEvent(new Event(UNAUTHORIZED_EVENT)) })
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("anonymous:-"))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it("me 500 is unavailable", async () => {
    fetchMock.mockResolvedValue(json(500, {}))
    renderAuth("prod")
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("unavailable:-"))
  })

  it("dev build is the local admin and makes no request", async () => {
    renderAuth("dev")
    expect(screen.getByTestId("s").textContent).toBe("signedIn:Local admin/admin")
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("StrictMode double mount makes one me request", async () => {
    fetchMock.mockResolvedValue(json(200, { user: null }))
    renderAuth("prod", true)
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("anonymous:-"))
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("reloads on a pageshow restored from the back/forward cache, prod only", async () => {
    const reload = vi.fn()
    vi.stubGlobal("location", { ...window.location, reload })
    fetchMock.mockResolvedValue(json(200, { user: null }))
    const { unmount } = renderAuth("prod", true)
    await waitFor(() => expect(screen.getByTestId("s").textContent).toBe("anonymous:-"))
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: false }))
    expect(reload).not.toHaveBeenCalled()
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))
    expect(reload).toHaveBeenCalledTimes(1)
    unmount()
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it("does not listen for pageshow on a dev build", () => {
    const reload = vi.fn()
    vi.stubGlobal("location", { ...window.location, reload })
    renderAuth("dev")
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))
    expect(reload).not.toHaveBeenCalled()
  })
})
