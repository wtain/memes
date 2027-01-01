import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import LookReviewPage from "./LookReviewPage"
import { makeMockApi } from "../test/mockApi"
import type { LookImage } from "../types/generated/all"

const img = (id: string, distance: number, verdict: string | null = null): LookImage =>
  ({ id, filename: `${id}.jpg`, width: 10, height: 10, distance, verdict })
const detail = {
  id: 3, kind: "subject", name: "cats", approved: 1, sure: 1, possible: 1, rejectedIds: [],
  looks: [{ id: 7, sureMax: 0.05, possibleMax: 0.1, approvedCount: 1 }, { id: 8, sureMax: null, possibleMax: 0.12, approvedCount: 2 }],
}
const page = {
  items: [img("a", 0.01, "approved"), img("b", 0.04), img("c", 0.08), img("d", 0.13)], hasMore: false,
  sureMax: 0.05, possibleMax: 0.1, proposedSureMax: 0.03, proposedPossibleMax: 0.09,
}

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    getLookConcept: vi.fn().mockResolvedValue(detail),
    listLookCandidates: vi.fn().mockResolvedValue(page),
    applyLookReview: vi.fn().mockResolvedValue(detail),
    renameLookConcept: vi.fn().mockResolvedValue({ ...detail, name: "kittens" }),
    ...overrides,
  })
  render(
    <MemoryRouter initialEntries={["/admin/concepts/3"]}>
      <Routes>
        <Route path="/admin/concepts" element={<p>List page</p>} />
        <Route path="/admin/concepts/:id" element={<LookReviewPage memesApi={api} />} />
      </Routes>
    </MemoryRouter>,
  )
  return api
}

const ready = () => screen.findByAltText("a.jpg")
const order = () => within(screen.getByRole("list", { name: "Candidates" })).getAllByRole("listitem")
  .map((li) => li.getAttribute("aria-label"))

describe("LookReviewPage", () => {
  it("shows images nearest first with both threshold lines in place", async () => {
    setup()
    await ready()
    expect(order()).toEqual(["a.jpg", "b.jpg", "Sure up to here", "c.jpg", "Possible up to here", "d.jpg"])
    expect(screen.getByRole("button", { name: "Approve a.jpg" })).toHaveAttribute("aria-pressed", "true")
  })

  it("moves a line when the threshold changes", async () => {
    setup()
    await ready()
    const sure = screen.getByLabelText("Sure up to")
    await userEvent.clear(sure)
    await userEvent.type(sure, "0.02")
    expect(order()).toEqual(["a.jpg", "Sure up to here", "b.jpg", "c.jpg", "Possible up to here", "d.jpg"])
  })

  it("applies only the changed decisions with the thresholds", async () => {
    const api = setup()
    await ready()
    await userEvent.click(screen.getByRole("button", { name: "Approve b.jpg" }))
    await userEvent.click(screen.getByRole("button", { name: "Reject c.jpg" }))
    await userEvent.click(screen.getByRole("button", { name: "Reject d.jpg" }))
    await userEvent.click(screen.getByRole("button", { name: "Reject d.jpg" }))  // toggled back off
    await userEvent.click(screen.getByRole("button", { name: "Apply" }))
    expect(api.applyLookReview).toHaveBeenCalledWith(
      3, 7, { approvedIds: ["b"], rejectedIds: ["c"], sureMax: 0.05, possibleMax: 0.1 })
    await vi.waitFor(() => expect(api.listLookCandidates).toHaveBeenCalledTimes(2))
  })

  it("an empty sure field means nothing is accepted automatically", async () => {
    const api = setup()
    await ready()
    await userEvent.clear(screen.getByLabelText("Sure up to"))
    await userEvent.click(screen.getByRole("button", { name: "Apply" }))
    expect(api.applyLookReview).toHaveBeenCalledWith(3, 7, expect.objectContaining({ sureMax: null }))
  })

  it("fills the proposed thresholds", async () => {
    setup()
    await ready()
    await userEvent.click(screen.getByRole("button", { name: "Use proposed (0.03, 0.09)" }))
    expect(screen.getByLabelText("Sure up to")).toHaveValue(0.03)
    expect(screen.getByLabelText("Possible up to")).toHaveValue(0.09)
  })

  it("switches between looks", async () => {
    const api = setup()
    await ready()
    await userEvent.click(screen.getByRole("button", { name: "Look 2" }))
    await vi.waitFor(() => expect(api.listLookCandidates).toHaveBeenLastCalledWith(3, 8, 0, 100))
  })

  it("draws no line after the last loaded image while more are on the server", async () => {
    setup({ listLookCandidates: vi.fn().mockResolvedValue({
      ...page, items: page.items.slice(0, 2), hasMore: true }) })
    await ready()
    expect(order()).toEqual(["a.jpg", "b.jpg"])
    expect(screen.getByText("The line after sure is further down.", { exact: false })).toBeInTheDocument()
  })

  it("reloads as many images as were loaded after Apply", async () => {
    const many = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => img(`m${from + i}`, 0.02))
    const listLookCandidates = vi.fn().mockImplementation(
      (_c: number, _l: number, offset: number, limit: number) =>
        Promise.resolve({ ...page, items: many(offset, Math.min(offset + limit, 450)), hasMore: offset + limit < 450 }))
    setup({ listLookCandidates })
    await screen.findByAltText("m0.jpg")
    await userEvent.click(screen.getByRole("button", { name: "Show more" }))
    await userEvent.click(screen.getByRole("button", { name: "Show more" }))
    await screen.findByAltText("m299.jpg")
    listLookCandidates.mockClear()
    await userEvent.click(screen.getByRole("button", { name: "Apply" }))
    await vi.waitFor(() => expect(listLookCandidates.mock.calls).toEqual([[3, 7, 0, 200], [3, 7, 200, 100]]))
    expect(await screen.findByAltText("m299.jpg")).toBeInTheDocument()
  }, 30000)

  it("says that deleting a look keeps the approved images, and a double click on delete does nothing", async () => {
    const api = setup()
    await ready()
    await userEvent.dblClick(screen.getByRole("button", { name: "Delete concept" }))
    expect(api.deleteLookConcept).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole("button", { name: "Delete this look" }))
    expect(screen.getByText("Approved images stay in the concept.")).toBeInTheDocument()
  })

  it("renames, and deletes only after a second click", async () => {
    const api = setup()
    await ready()
    const name = screen.getByLabelText("Name")
    await userEvent.clear(name)
    await userEvent.type(name, "kittens")
    await userEvent.click(screen.getByRole("button", { name: "Rename" }))
    expect(api.renameLookConcept).toHaveBeenCalledWith(3, "kittens")

    await userEvent.click(screen.getByRole("button", { name: "Delete concept" }))
    expect(api.deleteLookConcept).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole("button", { name: "Really delete concept" }))
    expect(api.deleteLookConcept).toHaveBeenCalledWith(3)
    expect(await screen.findByText("List page")).toBeInTheDocument()
  })
})
