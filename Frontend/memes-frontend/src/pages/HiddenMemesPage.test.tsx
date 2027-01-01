import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { StrictMode } from "react"
import { MemoryRouter } from "react-router-dom"
import HiddenMemesPage from "./HiddenMemesPage"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { featureForPath, isFeatureVisible } from "../features/visibility"
import { makeMockApi } from "../test/mockApi"
import type { CapabilitiesFeatures, HiddenImage } from "../types/generated/all"

function row(over: Partial<HiddenImage> = {}): HiddenImage {
  return { imageId: "m1", imageUrl: "/api/hidden-images/m1/image", note: "asked to remove", hiddenAt: "2026-12-30T10:00:00Z", hiddenBy: "Boss", ...over }
}

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}, stage: "dev" | "prod" = "prod") {
  const api = makeMockApi({ getImageUrl: vi.fn().mockImplementation((m: { imageUrl: string }) => `http://backend${m.imageUrl}`), ...overrides })
  const features: FeaturesValue = { stage, capabilities: null, role: "admin", auth: null, status: "ready", reload: () => undefined }
  render(
    <StrictMode>
      <FeaturesContext.Provider value={features}>
        <MemoryRouter><HiddenMemesPage memesApi={api} /></MemoryRouter>
      </FeaturesContext.Provider>
    </StrictMode>,
  )
  return api
}

const listOf = (...items: HiddenImage[]) => vi.fn().mockResolvedValue({ items, nextCursor: null })

describe("HiddenMemesPage", () => {
  it("shows the picture, the note, who and when", async () => {
    setup({ listHiddenMemes: listOf(row()) })
    expect(await screen.findByText("asked to remove")).toBeInTheDocument()
    expect(screen.getByText(/Hidden by Boss/)).toHaveTextContent(new Date("2026-12-30T10:00:00Z").toLocaleString())
    expect(document.querySelector('img[src="http://backend/api/hidden-images/m1/image"]')).not.toBeNull()
  })

  it("shows the id when this database has no picture or account", async () => {
    setup({ listHiddenMemes: listOf(row({ imageUrl: null, hiddenBy: null, note: null })) })
    expect(await screen.findByText("m1")).toBeInTheDocument()
    expect(document.querySelector("img")).toBeNull()
    expect(screen.getByText(/Hidden by an unknown account/)).toBeInTheDocument()
  })

  it("unhides and drops the row", async () => {
    const api = setup({ listHiddenMemes: listOf(row(), row({ imageId: "m2", note: "other" })) })
    fireEvent.click(await screen.findByRole("button", { name: "Unhide m1" }))
    await waitFor(() => expect(screen.queryByText("asked to remove")).not.toBeInTheDocument())
    expect(screen.getByText("other")).toBeInTheDocument()
    expect(api.unhideMeme).toHaveBeenCalledWith("m1")
  })

  it("keeps the row and says so when unhiding fails", async () => {
    setup({ listHiddenMemes: listOf(row()), unhideMeme: vi.fn().mockRejectedValue(new Error("x")) })
    fireEvent.click(await screen.findByRole("button", { name: "Unhide m1" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.")
    expect(screen.getByText("asked to remove")).toBeInTheDocument()
  })

  it("cannot unhide twice while the request runs, and an old failure goes away on retry", async () => {
    let fail: (reason: Error) => void = () => undefined
    const unhideMeme = vi.fn().mockImplementation(() => new Promise<void>((_, reject) => { fail = reject }))
    setup({ listHiddenMemes: listOf(row()), unhideMeme })
    const unhide = await screen.findByRole("button", { name: "Unhide m1" })
    fireEvent.click(unhide)
    expect(unhide).toBeDisabled()
    fail(new Error("x"))
    await screen.findByRole("alert")
    expect(unhide).toBeEnabled()
    fireEvent.click(unhide)
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("does not say nothing is hidden while there are more pages", async () => {
    setup({ listHiddenMemes: vi.fn().mockResolvedValue({ items: [], nextCursor: "c2" }) })
    expect(await screen.findByRole("button", { name: "Load more" })).toBeInTheDocument()
    expect(screen.queryByText("Nothing is hidden.")).not.toBeInTheDocument()
  })

  it("loads the next page with the cursor", async () => {
    // By argument, not by call count: StrictMode mounts the effect twice.
    const list = vi.fn().mockImplementation(async (cursor?: string) =>
      cursor === "c2" ? { items: [row({ imageId: "m2", note: "second" })], nextCursor: null } : { items: [row()], nextCursor: "c2" })
    setup({ listHiddenMemes: list })
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }))
    expect(await screen.findByText("second")).toBeInTheDocument()
    expect(screen.getByText("asked to remove")).toBeInTheDocument()
    expect(list).toHaveBeenLastCalledWith("c2")
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument()
  })

  it("is read only on dev", async () => {
    setup({ listHiddenMemes: listOf(row()) }, "dev")
    expect(await screen.findByText("asked to remove")).toBeInTheDocument()
    expect(screen.getByText("Memes are hidden on prod.")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Unhide/ })).not.toBeInTheDocument()
  })

  it("says when nothing is hidden", async () => {
    setup({ listHiddenMemes: listOf() })
    expect(await screen.findByText("Nothing is hidden.")).toBeInTheDocument()
  })

  it("says when the list cannot be loaded", async () => {
    setup({ listHiddenMemes: vi.fn().mockRejectedValue(new Error("x")) })
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.")
    expect(screen.queryByText("Nothing is hidden.")).not.toBeInTheDocument()
  })
})

describe("hiddenMemes feature", () => {
  it("owns the route", () => {
    expect(featureForPath("/admin/hidden")).toBe("hiddenMemes")
  })

  it("is shown on prod only to who the backend says may, and always on dev", () => {
    const on = { hiddenMemes: true } as CapabilitiesFeatures
    expect(isFeatureVisible("hiddenMemes", "prod", on)).toBe(true)
    expect(isFeatureVisible("hiddenMemes", "prod", {} as CapabilitiesFeatures)).toBe(false)
    expect(isFeatureVisible("hiddenMemes", "prod", null)).toBe(false)
    expect(isFeatureVisible("hiddenMemes", "dev", null)).toBe(true)
  })
})
