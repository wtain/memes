import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import SuggestNoteDialog from "./SuggestNoteDialog"
import { ContributionRequestError } from "../api/errors"
import { makeMockApi } from "../test/mockApi"
import type { Contribution, ContributionContext } from "../types/generated/all"

function pending(text: string): Contribution {
  return {
    id: "c1", kind: "note", imageId: "m1", imageUrl: "/api/images/m1", payload: { text }, status: "pending",
    createdAt: "2026-12-01T10:00:00Z", statusChangedAt: "2026-12-01T10:00:00Z", decision: null,
  }
}

function setup(context: ContributionContext, overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi(overrides)
  const onClose = vi.fn()
  const onSent = vi.fn()
  render(
    <StrictMode>
      <SuggestNoteDialog memesApi={api} imageId="m1" context={context} onClose={onClose} onSent={onSent} />
    </StrictMode>,
  )
  return { api, onClose, onSent }
}

describe("SuggestNoteDialog", () => {
  it("prefills the live note, counts characters and sends the full text", async () => {
    const { api, onSent } = setup({ note: "live note", pendingNote: null, pendingFlag: null })
    const box = screen.getByLabelText("Description note")
    expect(box).toHaveValue("live note")
    expect(screen.getByText("9 / 1000")).toBeInTheDocument()
    await userEvent.clear(box)
    await userEvent.type(box, "better")
    expect(screen.getByText("6 / 1000")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    await waitFor(() => expect(api.suggestNote).toHaveBeenCalledWith({ imageId: "m1", text: "better" }))
    await waitFor(() => expect(onSent).toHaveBeenCalled())
  })

  it("prefills the own pending note and says that sending again replaces it", () => {
    setup({ note: "live", pendingNote: pending("mine"), pendingFlag: null })
    expect(screen.getByLabelText("Description note")).toHaveValue("mine")
    expect(screen.getByText("You already suggested a note. Sending again replaces it.")).toBeInTheDocument()
  })

  it("treats a reviewed pending note as settled: live note prefilled, no replace hint", () => {
    const decided = { ...pending("old proposal"), decision: { result: "accepted" as const, comment: null, decidedAt: "2026-12-02T10:00:00Z" } }
    setup({ note: "live after accept", pendingNote: decided, pendingFlag: null })
    expect(screen.getByLabelText("Description note")).toHaveValue("live after accept")
    expect(screen.queryByText(/Sending again replaces it/)).not.toBeInTheDocument()
    expect(screen.getByText("Your last suggestion was reviewed. A new one will be reviewed separately.")).toBeInTheDocument()
  })

  it("says so and blocks sending when the text is over the limit", () => {
    const { api } = setup({ note: "x".repeat(1001), pendingNote: null, pendingFlag: null })
    expect(screen.getByText("Too long: at most 1000 characters.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send suggestion" })).toBeDisabled()
    expect(api.suggestNote).not.toHaveBeenCalled()
  })

  it("does not send an empty note", () => {
    const { api } = setup({ note: null, pendingNote: null, pendingFlag: null })
    expect(screen.getByRole("button", { name: "Send suggestion" })).toBeDisabled()
    expect(api.suggestNote).not.toHaveBeenCalled()
  })

  it.each([
    ["no_change", 409, "Nothing changed."],
    ["daily_cap", 429, "Daily limit reached."],
    ["too_long", 422, "That text is not acceptable."],
    ["bad_text", 422, "That text is not acceptable."],
    ["not_found", 404, "Something went wrong."],
  ])("shows a fixed message for %s", async (code, status, message) => {
    const { onSent } = setup(
      { note: null, pendingNote: null, pendingFlag: null },
      { suggestNote: vi.fn().mockRejectedValue(new ContributionRequestError(status, code)) },
    )
    await userEvent.type(screen.getByLabelText("Description note"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(message)
    expect(onSent).not.toHaveBeenCalled()
  })

  it("maps a rate-limit 429 (string detail) to the daily limit message and never shows server text", async () => {
    setup(
      { note: null, pendingNote: null, pendingFlag: null },
      { suggestNote: vi.fn().mockRejectedValue(new ContributionRequestError(429, "Too many requests, try again in a minute")) },
    )
    await userEvent.type(screen.getByLabelText("Description note"), "x")
    await userEvent.click(screen.getByRole("button", { name: "Send suggestion" }))
    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("Daily limit reached.")
    expect(alert).not.toHaveTextContent("Too many")
  })
})
