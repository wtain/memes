import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { createMemoryRouter, RouterProvider } from "react-router-dom"
import { HideMemeControl } from "./HideMemeControl"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import MemePage from "../pages/MemePage"
import { makeMockApi, DEFAULT_MOCK_MEME } from "../test/mockApi"
import { expectNoLatin, renderRussian } from "../test/russian"
import type { Role } from "../features/capabilities"
import type { Stage } from "../features/visibility"
import type { CapabilitiesFeatures } from "../types/generated/all"

const MAY_HIDE = { hiddenMemes: true } as CapabilitiesFeatures

function features(stage: Stage, role: Role | null, capabilities = role === "admin" ? MAY_HIDE : null): FeaturesValue {
  return { stage, role, capabilities, auth: null, status: "ready", reload: () => undefined }
}

function renderControl(stage: Stage, role: Role | null, api = makeMockApi()) {
  const onHidden = vi.fn()
  render(
    <StrictMode>
      <FeaturesContext.Provider value={features(stage, role)}>
        <HideMemeControl memesApi={api} imageId="i1" onHidden={onHidden} />
      </FeaturesContext.Provider>
    </StrictMode>,
  )
  return { api, onHidden }
}

describe("HideMemeControl", () => {
  it.each<[Stage, Role | null]>([["prod", "anonymous"], ["prod", "user"], ["prod", "contributor"], ["prod", null], ["dev", "admin"]])(
    "renders nothing on %s for %s", (stage, role) => {
      renderControl(stage, role)
      expect(screen.queryByRole("button")).not.toBeInTheDocument()
    })

  it.each<[string, CapabilitiesFeatures | null]>([["a backend without the feature", {} as CapabilitiesFeatures], ["no capabilities answer", null]])(
    "renders nothing on prod for an admin with %s", (_, capabilities) => {
      render(
        <FeaturesContext.Provider value={features("prod", "admin", capabilities)}>
          <HideMemeControl memesApi={makeMockApi()} imageId="i1" onHidden={() => undefined} />
        </FeaturesContext.Provider>,
      )
      expect(screen.queryByRole("button")).not.toBeInTheDocument()
    })

  it("cannot be confirmed twice while the request runs, and can be retried after a failure", async () => {
    let fail: (reason: Error) => void = () => undefined
    const hideMeme = vi.fn().mockImplementation(() => new Promise<void>((_, reject) => { fail = reject }))
    renderControl("prod", "admin", makeMockApi({ hideMeme }))
    fireEvent.click(screen.getByRole("button", { name: "Hide meme" }))
    const confirm = screen.getByRole("button", { name: "Hide" })
    fireEvent.click(confirm)
    expect(confirm).toBeDisabled()
    fail(new Error("x"))
    await screen.findByRole("alert")
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(hideMeme).toHaveBeenCalledTimes(2)
  })

  it("sends the trimmed note after a confirmation", async () => {
    const { api, onHidden } = renderControl("prod", "admin")
    fireEvent.click(screen.getByRole("button", { name: "Hide meme" }))
    expect(api.hideMeme).not.toHaveBeenCalled()
    const note = screen.getByLabelText("Reason (optional)")
    expect(note).toHaveAttribute("maxlength", "500")
    fireEvent.change(note, { target: { value: "  asked  " } })
    fireEvent.click(screen.getByRole("button", { name: "Hide" }))
    await waitFor(() => expect(onHidden).toHaveBeenCalledTimes(1))
    expect(api.hideMeme).toHaveBeenCalledWith("i1", "asked")
  })

  it("sends a blank note as null", async () => {
    const { api } = renderControl("prod", "admin")
    fireEvent.click(screen.getByRole("button", { name: "Hide meme" }))
    fireEvent.click(screen.getByRole("button", { name: "Hide" }))
    await waitFor(() => expect(api.hideMeme).toHaveBeenCalledWith("i1", null))
  })

  it("keeps the dialog and says so when hiding fails", async () => {
    const { onHidden } = renderControl("prod", "admin", makeMockApi({ hideMeme: vi.fn().mockRejectedValue(new Error("x")) }))
    fireEvent.click(screen.getByRole("button", { name: "Hide meme" }))
    fireEvent.click(screen.getByRole("button", { name: "Hide" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not hide this meme. It is still visible.")
    expect(screen.getByRole("dialog")).toBeInTheDocument()
    expect(onHidden).not.toHaveBeenCalled()
  })

  it("closes without a call on Cancel", () => {
    const { api } = renderControl("prod", "admin")
    fireEvent.click(screen.getByRole("button", { name: "Hide meme" }))
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(api.hideMeme).not.toHaveBeenCalled()
  })

  it("is in Russian", () => {
    const { container } = renderRussian(<HideMemeControl memesApi={makeMockApi()} imageId="i1" onHidden={() => undefined} />,
      { features: { stage: "prod", role: "admin", capabilities: MAY_HIDE } })
    fireEvent.click(screen.getByRole("button"))
    expectNoLatin(container)
  })
})

describe("MemePage after hiding", () => {
  function renderPage(api = makeMockApi()) {
    const router = createMemoryRouter(
      [{ path: "/memes/:id", element: <MemePage memesApi={api} /> }],
      { initialEntries: [`/memes/${DEFAULT_MOCK_MEME.id}`] },
    )
    render(
      <StrictMode>
        <FeaturesContext.Provider value={features("prod", "admin")}>
          <RouterProvider router={router} />
        </FeaturesContext.Provider>
      </StrictMode>,
    )
    return api
  }

  async function hide() {
    fireEvent.click(await screen.findByRole("button", { name: "Hide meme" }))
    fireEvent.click(screen.getByRole("button", { name: "Hide" }))
    await screen.findByText("This meme is hidden")
  }

  it("shows the notice instead of the meme, with a link to the list", async () => {
    renderPage()
    await hide()
    expect(screen.queryByText(`Meme ${DEFAULT_MOCK_MEME.id}`)).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Hide meme" })).not.toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Hidden memes" })).toHaveAttribute("href", "/admin/hidden")
  })

  it("Undo unhides and loads the meme again", async () => {
    const api = renderPage()
    await hide()
    fireEvent.click(screen.getByRole("button", { name: "Undo" }))
    await screen.findByText(`Meme ${DEFAULT_MOCK_MEME.id}`)
    expect(api.unhideMeme).toHaveBeenCalledWith(DEFAULT_MOCK_MEME.id)
    expect(api.getMeme).toHaveBeenCalledTimes(2)
  })

  it("Undo cannot be pressed twice, and an old failure goes away on retry", async () => {
    let fail: (reason: Error) => void = () => undefined
    const unhideMeme = vi.fn().mockImplementation(() => new Promise<void>((_, reject) => { fail = reject }))
    renderPage(makeMockApi({ unhideMeme }))
    await hide()
    const undo = screen.getByRole("button", { name: "Undo" })
    fireEvent.click(undo)
    expect(undo).toBeDisabled()
    fail(new Error("x"))
    await screen.findByRole("alert")
    expect(undo).toBeEnabled()
    fireEvent.click(undo)
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("stays on the notice and says so when Undo fails", async () => {
    renderPage(makeMockApi({ unhideMeme: vi.fn().mockRejectedValue(new Error("x")) }))
    await hide()
    fireEvent.click(screen.getByRole("button", { name: "Undo" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not unhide this meme. It is still hidden.")
    expect(screen.getByText("This meme is hidden")).toBeInTheDocument()
  })
})
