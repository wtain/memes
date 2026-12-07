import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import { MemoryRouter } from "react-router-dom"
import MySuggestionsPage from "./MySuggestionsPage"
import { ContributionRequestError } from "../api/errors"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { makeMockApi } from "../test/mockApi"
import type { Contribution } from "../types/generated/all"

function row(over: Partial<Contribution> = {}): Contribution {
  return {
    id: "c1", kind: "note", imageId: "m1", imageUrl: "/api/images/m1", payload: { text: "a note" }, status: "pending",
    createdAt: "2026-12-01T10:00:00Z", statusChangedAt: "2026-12-01T10:00:00Z", decision: null, ...over,
  }
}

function features(stage: "dev" | "prod"): FeaturesValue {
  return { stage, capabilities: null, role: null, auth: null, status: "ready", reload: () => undefined }
}

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}, stage: "dev" | "prod" = "prod") {
  const api = makeMockApi(overrides)
  render(
    <StrictMode>
      <FeaturesContext.Provider value={features(stage)}>
        <MemoryRouter><MySuggestionsPage memesApi={api} /></MemoryRouter>
      </FeaturesContext.Provider>
    </StrictMode>,
  )
  return api
}

describe("MySuggestionsPage", () => {
  it("lists rows with thumbnail, kind, proposal and a text state chip", async () => {
    setup({
      listMyContributions: vi.fn().mockResolvedValue({
        items: [
          row(),
          row({ id: "c2", kind: "flag", payload: { reason: "duplicate", comment: "same", duplicateOf: "m9" }, status: "withdrawn" }),
          row({ id: "c3", payload: { text: "old" }, status: "superseded" }),
        ],
        nextCursor: null,
      }),
    })
    expect(await screen.findByText("a note")).toBeInTheDocument()
    expect(screen.getByText("Waiting")).toBeInTheDocument()
    expect(screen.getByText("Withdrawn")).toBeInTheDocument()
    expect(screen.getByText("Replaced by a newer suggestion")).toBeInTheDocument()
    expect(screen.getByText(/Duplicate of another meme/)).toBeInTheDocument()
    expect(document.querySelector('img[src="http://example.com/api/images/m1"]')).not.toBeNull()
  })

  it("offers Withdraw on waiting rows only, with the hint, and reloads after it", async () => {
    // StrictMode mounts the effect twice, so the answer depends on whether a withdraw happened, not on the call count.
    let withdrawn = false
    const list = vi.fn().mockImplementation(async () => ({
      items: [row({ status: withdrawn ? "withdrawn" : "pending" }), row({ id: "c3", status: "withdrawn" })], nextCursor: null,
    }))
    const api = setup({ listMyContributions: list, withdrawContribution: vi.fn().mockImplementation(async () => { withdrawn = true }) })
    await screen.findByText("Waiting")
    expect(screen.getAllByRole("button", { name: "Withdraw" })).toHaveLength(1)
    expect(screen.getByText("It may already be under review.")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Withdraw" }))
    await waitFor(() => expect(api.withdrawContribution).toHaveBeenCalledWith("c1"))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument())
    expect(screen.queryByText("Waiting")).not.toBeInTheDocument()
  })

  it("shows a fixed message when the withdraw was already settled", async () => {
    setup({
      listMyContributions: vi.fn().mockResolvedValue({ items: [row()], nextCursor: null }),
      withdrawContribution: vi.fn().mockRejectedValue(new ContributionRequestError(409, "not_pending")),
    })
    await userEvent.click(await screen.findByRole("button", { name: "Withdraw" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("It was already settled.")
  })

  it("pages with the cursor", async () => {
    const list = vi.fn().mockImplementation(async (cursor?: string) =>
      cursor === "cur1"
        ? { items: [row({ id: "c9", payload: { text: "second page" } })], nextCursor: null }
        : { items: [row()], nextCursor: "cur1" })
    setup({ listMyContributions: list })
    await userEvent.click(await screen.findByRole("button", { name: "Show more" }))
    expect(await screen.findByText("second page")).toBeInTheDocument()
    expect(list).toHaveBeenLastCalledWith("cur1")
    expect(screen.getByText("a note")).toBeInTheDocument()
  })

  it("keeps the reserved decision copy", async () => {
    setup({
      listMyContributions: vi.fn().mockResolvedValue({
        items: [
          row({ id: "a", kind: "flag", payload: { reason: "offensive" }, decision: { result: "accepted", comment: null, decidedAt: "2026-12-02T10:00:00Z" } }),
          row({ id: "r", decision: { result: "rejected", comment: null, decidedAt: "2026-12-02T10:00:00Z" } }),
        ],
        nextCursor: null,
      }),
    })
    expect(await screen.findByText("Accepted")).toBeInTheDocument()
    expect(screen.getByText("Not accepted")).toBeInTheDocument()
    expect(screen.getByText("The meme will leave the site with a later update.")).toBeInTheDocument()
  })

  it("shows the owner's comment as plain text, for either result, and nothing when there is none", async () => {
    setup({
      listMyContributions: vi.fn().mockResolvedValue({
        items: [
          row({ id: "r", decision: { result: "rejected", comment: "Not quite right <b>sorry</b>", decidedAt: "2026-12-02T10:00:00Z" } }),
          row({ id: "a", payload: { text: "other note" }, decision: { result: "accepted", comment: "Thanks!", decidedAt: "2026-12-02T10:00:00Z" } }),
          row({ id: "n", payload: { text: "third" }, decision: { result: "accepted", comment: null, decidedAt: "2026-12-02T10:00:00Z" } }),
        ],
        nextCursor: null,
      }),
    })
    expect(await screen.findByText("Thanks!")).toBeInTheDocument()
    const hostile = screen.getByText(/Not quite right/)
    expect(hostile.textContent).toContain("<b>sorry</b>")
    expect(document.querySelector("b")).toBeNull()
    expect(screen.getAllByText("Comment from the reviewer:")).toHaveLength(2)
  })

  it("renders hostile text escaped", async () => {
    setup({
      listMyContributions: vi.fn().mockResolvedValue({
        items: [row({ payload: { text: '<img src=x onerror="alert(1)"><b>bold</b>' } })], nextCursor: null,
      }),
    })
    const cell = await screen.findByText(/onerror/)
    expect(cell.textContent).toContain("<b>bold</b>")
    expect(within(cell).queryByRole("img")).toBeNull()
    expect(document.querySelector("b")).toBeNull()
  })

  it("says suggestions are made on prod when shown on a dev build", async () => {
    const api = setup({}, "dev")
    expect(await screen.findByText("Suggestions are made on the prod site")).toBeInTheDocument()
    expect(api.listMyContributions).not.toHaveBeenCalled()
  })

  it("shows an empty state", async () => {
    setup({ listMyContributions: vi.fn().mockResolvedValue({ items: [], nextCursor: null }) })
    expect(await screen.findByText("You have no suggestions yet.")).toBeInTheDocument()
  })

  it("shows a fixed message when loading fails", async () => {
    setup({ listMyContributions: vi.fn().mockRejectedValue(new ContributionRequestError(500)) })
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.")
  })
})
