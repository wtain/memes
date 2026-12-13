import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import SuggestFlagDialog from "./SuggestFlagDialog"
import { parseMemeId } from "./parseMemeId"
import { ContributionRequestError } from "../api/errors"
import { makeMockApi } from "../test/mockApi"

const UUID = "123e4567-e89b-12d3-a456-426614174000"

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi(overrides)
  const onSent = vi.fn()
  render(
    <StrictMode>
      <SuggestFlagDialog memesApi={api} imageId="m1" pendingFlag={null} onClose={vi.fn()} onSent={onSent} />
    </StrictMode>,
  )
  return { api, onSent }
}

describe("parseMemeId", () => {
  it("takes a bare id, a page address or an address with a query", () => {
    expect(parseMemeId(UUID)).toBe(UUID)
    expect(parseMemeId(`  https://memes.example.org/memes/${UUID}?x=1#top `)).toBe(UUID)
    expect(parseMemeId(`/memes/${UUID}/`)).toBe(UUID)
  })
  it("refuses anything else", () => {
    expect(parseMemeId("")).toBeNull()
    expect(parseMemeId("hello")).toBeNull()
    expect(parseMemeId("https://example.org/explore")).toBeNull()
  })
})

describe("SuggestFlagDialog", () => {
  it("offers the five reasons", () => {
    setup()
    for (const label of ["Duplicate of another meme", "Not a meme", "Offensive", "Broken image", "Other"]) {
      expect(screen.getByRole("radio", { name: label })).toBeInTheDocument()
    }
  })

  it("sends a reason with an optional comment", async () => {
    const { api, onSent } = setup()
    await userEvent.click(screen.getByRole("radio", { name: "Offensive" }))
    await userEvent.type(screen.getByLabelText("Comment"), "rude")
    expect(screen.getByText("4 / 300")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    await waitFor(() => expect(api.suggestFlag).toHaveBeenCalledWith({ imageId: "m1", reason: "offensive", comment: "rude" }))
    await waitFor(() => expect(onSent).toHaveBeenCalled())
  })

  it("needs a comment for Other", async () => {
    const { api } = setup()
    await userEvent.click(screen.getByRole("radio", { name: "Other" }))
    expect(screen.getByRole("button", { name: "Send suggestion" })).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Comment"), "why")
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    await waitFor(() => expect(api.suggestFlag).toHaveBeenCalledWith({ imageId: "m1", reason: "other", comment: "why" }))
  })

  it("parses the other meme of a duplicate to an id", async () => {
    const { api } = setup()
    await userEvent.click(screen.getByRole("radio", { name: "Duplicate of another meme" }))
    expect(screen.getByRole("button", { name: "Send suggestion" })).toBeDisabled()
    await userEvent.type(screen.getByLabelText("Other meme (page address or id)"), `https://x.org/memes/${UUID}`)
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    await waitFor(() => expect(api.suggestFlag).toHaveBeenCalledWith({ imageId: "m1", reason: "duplicate", duplicateOf: UUID }))
  })

  it("says the address is not valid and sends nothing", async () => {
    const { api } = setup()
    await userEvent.click(screen.getByRole("radio", { name: "Duplicate of another meme" }))
    await userEvent.type(screen.getByLabelText("Other meme (page address or id)"), "nonsense")
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("That meme address is not valid.")
    expect(api.suggestFlag).not.toHaveBeenCalled()
  })

  it.each([
    ["no_change", 409, "Nothing changed."],
    ["daily_cap", 429, "Daily limit reached."],
    ["comment_required", 422, "Please add a short comment."],
    ["bad_duplicate", 422, "That meme address is not valid."],
    ["bad_text", 422, "That text is not acceptable."],
    ["whatever", 500, "Something went wrong."],
  ])("shows a fixed message for %s", async (code, status, message) => {
    setup({ suggestFlag: vi.fn().mockRejectedValue(new ContributionRequestError(status, code)) })
    await userEvent.click(screen.getByRole("radio", { name: "Not a meme" }))
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(message)
  })
})

describe("SuggestFlagDialog with a reviewed pending flag", () => {
  it("does not prefill or offer replacement", () => {
    const decided = {
      id: "c1", kind: "flag" as const, imageId: "m1", imageUrl: "/api/images/m1", payload: { reason: "offensive", comment: "old" },
      status: "pending" as const, createdAt: "2026-12-01T10:00:00Z", statusChangedAt: "2026-12-01T10:00:00Z",
      decision: { result: "rejected" as const, comment: "no", decidedAt: "2026-12-02T10:00:00Z" },
    }
    render(<SuggestFlagDialog memesApi={makeMockApi()} imageId="m1" pendingFlag={decided} onClose={vi.fn()} onSent={vi.fn()} />)
    expect(screen.queryByText(/Sending again replaces it/)).not.toBeInTheDocument()
    expect(screen.getByRole("radio", { name: "Offensive" })).not.toBeChecked()
    expect(screen.getByText("Your last suggestion was reviewed. A new one will be reviewed separately.")).toBeInTheDocument()
  })
})
