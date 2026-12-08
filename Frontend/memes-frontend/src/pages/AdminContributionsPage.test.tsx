import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import { MemoryRouter } from "react-router-dom"
import AdminContributionsPage from "./AdminContributionsPage"
import { ContributionRequestError } from "../api/errors"
import { REVIEW_CODES } from "../contributions/review/messages"
import { makeMockApi } from "../test/mockApi"
import type { ContributionReviewItem } from "../types/generated/all"

const UUID = "123e4567-e89b-12d3-a456-426614174000"

function item(over: Partial<ContributionReviewItem> = {}): ContributionReviewItem {
  return {
    id: "c1", kind: "note", contributorId: "u1", contributorName: "Ann", contributorDisabled: false, imageId: "m1",
    imageUrl: "/api/images/m1", payload: { text: "the dog sat" }, payloadProblem: null, status: "pending",
    createdAt: "2026-12-01T10:00:00Z", decision: null, earlierDecision: null, imageStatus: "active",
    currentNote: "the cat sat", currentlyFlagged: false, alreadyFlagged: false, ...over,
  }
}

function setup(items: ContributionReviewItem[], overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    listContributionReview: vi.fn().mockResolvedValue({ items, nextCursor: null }),
    listContributionContributors: vi.fn().mockResolvedValue([
      { userId: "u1", displayName: "Ann", disabled: false, pending: 2 },
      { userId: "u2", displayName: null, disabled: true, pending: 0 },
    ]),
    ...overrides,
  })
  render(
    <StrictMode>
      <MemoryRouter><AdminContributionsPage memesApi={api} /></MemoryRouter>
    </StrictMode>,
  )
  return api
}

describe("AdminContributionsPage", () => {
  it("shows a note row with the contributor, current note, proposal, diff and a prefilled final text", async () => {
    const api = setup([item()])
    expect(await screen.findByText("Ann", { selector: "strong" })).toBeInTheDocument()
    expect(screen.getByText("Current note")).toBeInTheDocument()
    expect(screen.getByLabelText("Final text")).toHaveValue("the dog sat")
    const diff = screen.getByLabelText("Changes")
    expect(diff.querySelector("del")).toHaveTextContent("cat")
    expect(diff.querySelector("ins")).toHaveTextContent("dog")
    expect(api.listContributionReview).toHaveBeenCalledWith({ state: "pending" })
  })

  it("accept sends no finalText when the text is unchanged, with the comment", async () => {
    const decided = item({ decision: { result: "accepted", comment: "thanks", decidedAt: "2026-12-02T10:00:00Z" } })
    const api = setup([item()], { decideContribution: vi.fn().mockResolvedValue(decided) })
    await screen.findByText("Ann", { selector: "strong" })
    await userEvent.type(screen.getByLabelText("Comment"), "thanks")
    await userEvent.click(screen.getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("c1", { decision: "accepted", comment: "thanks" }))
    expect(await screen.findByText("Accepted")).toBeInTheDocument()
    expect(screen.getByText("thanks")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Accept" })).not.toBeInTheDocument()
  })

  it("accept sends finalText when it was edited", async () => {
    const api = setup([item()], { decideContribution: vi.fn().mockResolvedValue(item()) })
    await screen.findByText("Ann", { selector: "strong" })
    const box = screen.getByLabelText("Final text")
    await userEvent.clear(box)
    await userEvent.type(box, "better words")
    await userEvent.click(screen.getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("c1", { decision: "accepted", finalText: "better words" }))
  })

  it("reject sends no finalText even after an edit", async () => {
    const api = setup([item()], { decideContribution: vi.fn().mockResolvedValue(item()) })
    await screen.findByText("Ann", { selector: "strong" })
    await userEvent.type(screen.getByLabelText("Final text"), " more")
    await userEvent.click(screen.getByRole("button", { name: "Reject" }))
    await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("c1", { decision: "rejected" }))
  })

  it("shows a flag row with reason, comment and a link to the other meme", async () => {
    setup([item({ id: "f1", kind: "flag", payload: { reason: "duplicate", comment: "same one", duplicateOf: UUID } })])
    expect(await screen.findByText(/Duplicate of another meme/)).toBeInTheDocument()
    expect(screen.getByText("same one")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: UUID })).toHaveAttribute("href", `/memes/${UUID}`)
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled()
  })

  it("sends a changed duplicate address as duplicateOf", async () => {
    const other = "223e4567-e89b-12d3-a456-426614174999"
    const api = setup([item({ id: "f1", kind: "flag", payload: { reason: "duplicate", duplicateOf: UUID } })], {
      decideContribution: vi.fn().mockResolvedValue(item()),
    })
    await screen.findByText(/Duplicate of another meme/)
    await userEvent.type(screen.getByLabelText("Keeper meme (page address or id)"), `https://x.test/memes/${other}`)
    await userEvent.click(screen.getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("f1", { decision: "accepted", duplicateOf: other }))
  })

  it("greys out withdrawn and superseded rows and offers no buttons", async () => {
    setup([item({ id: "w", status: "withdrawn" }), item({ id: "s", status: "superseded" })])
    expect(await screen.findByText("Withdrawn")).toBeInTheDocument()
    expect(screen.getByText("Replaced by a newer suggestion")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Accept" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument()
  })

  it("shows the decision of an already decided row without buttons", async () => {
    setup([item({ decision: { result: "rejected", comment: "not now", decidedAt: "2026-12-02T10:00:00Z" } })])
    expect(await screen.findByText("Rejected")).toBeInTheDocument()
    expect(screen.getByText("not now")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Accept" })).not.toBeInTheDocument()
  })

  it("shows a fixed unreadable message, disables Accept and still allows Reject", async () => {
    const api = setup([item({ payload: null, payloadProblem: "too_large" })], { decideContribution: vi.fn().mockResolvedValue(item()) })
    expect(await screen.findByText("Unreadable suggestion.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled()
    expect(screen.queryByLabelText("Final text")).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Reject" }))
    await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("c1", { decision: "rejected" }))
  })

  it("renders hostile text as text", async () => {
    const hostile = '<img src=x onerror="alert(1)">'
    const { container } = (() => {
      setup([item({ payload: { text: hostile }, currentNote: hostile, contributorName: hostile })])
      return { container: document.body }
    })()
    await screen.findByLabelText("Final text")
    expect(container.querySelector("img[src='x']")).toBeNull()
    expect(screen.getByLabelText("Final text")).toHaveValue(hostile)
    expect(container.textContent).toContain(hostile)
  })

  it("maps every error code to its fixed message and never shows server text", async () => {
    for (const code of REVIEW_CODES) {
      const decide = vi.fn().mockRejectedValue(new ContributionRequestError(409, code))
      const { unmount } = render(
        <MemoryRouter>
          <AdminContributionsPage memesApi={makeMockApi({
            listContributionReview: vi.fn().mockResolvedValue({ items: [item()], nextCursor: null }),
            decideContribution: decide,
          })} />
        </MemoryRouter>,
      )
      await userEvent.click(await screen.findByRole("button", { name: "Reject" }))
      const alert = await screen.findByRole("alert")
      expect(alert.textContent).not.toBe("Something went wrong.")
      unmount()
    }
    const { unmount } = render(
      <MemoryRouter>
        <AdminContributionsPage memesApi={makeMockApi({
          listContributionReview: vi.fn().mockResolvedValue({ items: [item()], nextCursor: null }),
          decideContribution: vi.fn().mockRejectedValue(new ContributionRequestError(500, "unheard_of")),
        })} />
      </MemoryRouter>,
    )
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.")
    unmount()
  })

  it("filters by kind, contributor and state and reloads", async () => {
    const api = setup([item()])
    await screen.findByText("Ann", { selector: "strong" })
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "flag")
    await waitFor(() => expect(api.listContributionReview).toHaveBeenLastCalledWith({ state: "pending", kind: "flag" }))
    await userEvent.selectOptions(screen.getByLabelText("Contributor"), "u1")
    await waitFor(() => expect(api.listContributionReview).toHaveBeenLastCalledWith({ state: "pending", kind: "flag", user: "u1" }))
    await userEvent.selectOptions(screen.getByLabelText("State"), "all")
    await waitFor(() => expect(api.listContributionReview).toHaveBeenLastCalledWith({ state: "all", kind: "flag", user: "u1" }))
    const select = screen.getByLabelText("Contributor")
    expect(within(select).getByRole("option", { name: "Unknown contributor (disabled)" })).toBeInTheDocument()
  })

  it("pages with show more", async () => {
    // StrictMode mounts the effect twice, so the answer depends on the cursor, not on the call order.
    const list = vi.fn().mockImplementation(async (params: { cursor?: string }) => params.cursor === undefined
      ? { items: [item()], nextCursor: "cur" }
      : { items: [item({ id: "c2", payload: { text: "second" } })], nextCursor: null })
    const api = setup([], { listContributionReview: list })
    await userEvent.click(await screen.findByRole("button", { name: "Show more" }))
    await waitFor(() => expect(api.listContributionReview).toHaveBeenLastCalledWith({ state: "pending", cursor: "cur" }))
    expect(await screen.findAllByLabelText("Final text")).toHaveLength(2)
  })

  it("shows a row once when the next page repeats its id, with the newer data", async () => {
    const list = vi.fn().mockImplementation(async (params: { cursor?: string }) => params.cursor === undefined
      ? { items: [item()], nextCursor: "cur" }
      : { items: [item({ decision: { result: "rejected", comment: "newer", decidedAt: "2026-12-02T10:00:00Z" } })], nextCursor: null })
    setup([], { listContributionReview: list })
    await userEvent.click(await screen.findByRole("button", { name: "Show more" }))
    expect(await screen.findByText("newer")).toBeInTheDocument()
    expect(screen.getAllByRole("listitem")).toHaveLength(1)
  })

  it("drops a show-more result that arrives after the filters changed", async () => {
    let release: (page: unknown) => void = () => undefined
    const late = new Promise((resolve) => { release = resolve })
    const list = vi.fn().mockImplementation((params: { cursor?: string; kind?: string }) => {
      if (params.cursor !== undefined) return late
      if (params.kind === "flag") return Promise.resolve({ items: [item({ id: "f1", kind: "flag", payload: { reason: "other", comment: "flagged one" } })], nextCursor: null })
      return Promise.resolve({ items: [item()], nextCursor: "cur" })
    })
    setup([], { listContributionReview: list })
    await userEvent.click(await screen.findByRole("button", { name: "Show more" }))
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "flag")
    expect(await screen.findByText("flagged one")).toBeInTheDocument()
    release({ items: [item({ id: "late", payload: { text: "late note" } })], nextCursor: null })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.getByText("flagged one")).toBeInTheDocument()
    expect(screen.queryByText("late note")).not.toBeInTheDocument()
    expect(screen.queryByText("Loading...")).not.toBeInTheDocument()
  })

  it("names the image link and links a duplicate only when it is a real meme id", async () => {
    setup([item({ id: "f1", kind: "flag", payload: { reason: "duplicate", duplicateOf: '"><script>x</script>' } })])
    expect(await screen.findByRole("link", { name: "Open meme" })).toHaveAttribute("href", "/memes/m1")
    expect(screen.queryByRole("link", { name: /script/ })).not.toBeInTheDocument()
    expect(screen.getByText("That meme address is not valid.")).toBeInTheDocument()
  })

  describe("upload rows (A6)", () => {
    const SHA = "ab".repeat(32)
    const upload = (over: Partial<ContributionReviewItem> = {}) => item({
      id: "up1", kind: "upload", imageId: null, imageUrl: null, payload: { fileName: "cat picture.jpg", sha256: SHA, size: "3145728" },
      imageStatus: null, currentNote: null, ...over,
    })
    const INBOX_NOTE = "Uploaded file: cat picture.jpg, 3.0 MB. The file comes to the ingestion inbox with a pull; it is ingested like any other file."

    it("shows the file name, size, sha256 and the inbox note, with no image, no link and no edit fields", async () => {
      setup([upload()])
      expect(await screen.findByText(INBOX_NOTE)).toBeInTheDocument()
      expect(screen.getByText(/^Upload from/)).toBeInTheDocument()
      expect(screen.getByText(`sha256 ${SHA}`)).toBeInTheDocument()
      expect(document.querySelector("img")).toBeNull()
      expect(screen.queryByRole("link")).not.toBeInTheDocument()
      expect(screen.queryByLabelText("Final text")).not.toBeInTheDocument()
      expect(screen.queryByLabelText("Keeper meme (page address or id)")).not.toBeInTheDocument()
      expect(screen.queryByText(/Flag:/)).not.toBeInTheDocument()
      expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled()
      expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled()
    })

    it("accept and reject send only the decision and the comment", async () => {
      const decide = vi.fn().mockImplementation(async (id: string, request: { decision: "accepted" | "rejected" }) =>
        upload({ id, decision: { result: request.decision, comment: null, decidedAt: "2026-12-02T10:00:00Z" } }))
      const api = setup([upload(), upload({ id: "up2" })], { decideContribution: decide })
      await screen.findAllByText(INBOX_NOTE)
      await userEvent.type(screen.getAllByLabelText("Comment")[1], "no thanks")
      await userEvent.click(screen.getAllByRole("button", { name: "Reject" })[1])
      await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("up2", { decision: "rejected", comment: "no thanks" }))
      expect(await screen.findByText("Rejected")).toBeInTheDocument()
      await userEvent.click(screen.getByRole("button", { name: "Accept" }))
      await waitFor(() => expect(api.decideContribution).toHaveBeenCalledWith("up1", { decision: "accepted" }))
      expect(await screen.findByText("Accepted")).toBeInTheDocument()
    })

    it("renders a hostile file name as text and an unreadable upload as unreadable", async () => {
      const hostile = '<img src=x onerror="alert(1)">.jpg'
      setup([upload({ payload: { fileName: hostile, sha256: SHA, size: "1" } }), upload({ id: "bad", payload: null, payloadProblem: "invalid" })])
      expect(await screen.findByText(/onerror/)).toHaveTextContent(`Uploaded file: ${hostile}, less than 0.1 MB.`)
      expect(document.querySelector("img")).toBeNull()
      expect(screen.getByText("Unreadable suggestion.")).toBeInTheDocument()
      expect(screen.getAllByRole("button", { name: "Accept" })[1]).toBeDisabled()
    })

    it("filters by the upload kind", async () => {
      const api = setup([upload()])
      await screen.findByText(INBOX_NOTE)
      await userEvent.selectOptions(screen.getByLabelText("Kind"), "upload")
      await waitFor(() => expect(api.listContributionReview).toHaveBeenLastCalledWith({ state: "pending", kind: "upload" }))
      expect(within(screen.getByLabelText("Kind")).getByRole("option", { name: "Uploads" })).toBeInTheDocument()
    })
  })

  it("shows the payload of a hash mismatch read-only, Accept disabled, Reject allowed", async () => {
    setup([item({ payloadProblem: "hash_mismatch" })])
    expect(await screen.findByText(/does not match its stored hash/)).toBeInTheDocument()
    expect(screen.getByText("the dog sat", { selector: "p.whitespace-pre-wrap" })).toBeInTheDocument()
    expect(screen.queryByLabelText("Final text")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled()
  })
})
