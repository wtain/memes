import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import LookConceptsPage from "./LookConceptsPage"
import { LookConceptRequestError } from "../api/errors"
import { makeMockApi } from "../test/mockApi"
import type { LookImage } from "../types/generated/all"

const img = (id: string): LookImage => ({ id, filename: `${id}.jpg`, width: 10, height: 10, distance: 0.01, verdict: null })
const concept = { id: 3, kind: "subject", name: "cats", approved: 2, sure: 1, possible: 4, lookCount: 1, coverImageId: "c1" }
const suggestion = { id: 5, size: 3, share: 0.91, suggestedName: "drake", imageCount: 3, images: [img("a"), img("b")] }

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    listLookConcepts: vi.fn().mockResolvedValue({ items: [concept] }),
    listLookSuggestions: vi.fn().mockResolvedValue({ items: [suggestion], hasMore: false }),
    getLookSuggestion: vi.fn().mockResolvedValue({ ...suggestion, images: [img("a"), img("b")], hasMore: true }),
    createLookConcept: vi.fn().mockResolvedValue({ ...concept, id: 9, looks: [] }),
    addConceptLook: vi.fn().mockResolvedValue({ ...concept, looks: [] }),
    getLookConcept: vi.fn().mockResolvedValue({ ...concept, looks: [], rejectedIds: [] }),
    ...overrides,
  })
  render(
    <MemoryRouter initialEntries={["/admin/concepts"]}>
      <Routes>
        <Route path="/admin/concepts" element={<LookConceptsPage memesApi={api} />} />
        <Route path="/admin/concepts/:id" element={<p>Review page</p>} />
      </Routes>
    </MemoryRouter>,
  )
  return api
}

const group = () => screen.findByRole("listitem", { name: "Suggestion 5" })

describe("LookConceptsPage", () => {
  it("shows concepts with their counts and suggestions with their images", async () => {
    setup()
    expect(await screen.findByRole("link", { name: /cats/ })).toHaveAttribute("href", "/admin/concepts/3")
    expect(screen.getByText("2 approved, 1 sure, 4 possible")).toBeInTheDocument()
    expect(within(await group()).getAllByRole("img")).toHaveLength(2)
    expect(within(await group()).getByText("3 different images, share 0.91")).toBeInTheDocument()
  })

  it("creates a concept from the shown images: unticked are rejected, unseen ones are not sent", async () => {
    const api = setup()
    await userEvent.click(within(await group()).getByRole("button", { name: "New concept" }))
    expect(api.getLookSuggestion).toHaveBeenCalledWith(5, 0, 100)
    await userEvent.click(await screen.findByRole("button", { name: "Exclude b.jpg" }))
    expect(screen.getByLabelText("Name")).toHaveValue("drake")
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "template")
    await userEvent.click(screen.getByRole("button", { name: "Create" }))
    expect(api.createLookConcept).toHaveBeenCalledWith(
      { kind: "template", name: "drake", suggestionId: 5, approvedIds: ["a"], rejectedIds: ["b"] })
    expect(await screen.findByText("Review page")).toBeInTheDocument()
  })

  it("loads more images of a group before creating", async () => {
    const getLookSuggestion = vi.fn()
      .mockResolvedValueOnce({ ...suggestion, images: [img("a")], hasMore: true })
      .mockResolvedValueOnce({ ...suggestion, images: [img("b")], hasMore: false })
    const api = setup({ getLookSuggestion })
    await userEvent.click(within(await group()).getByRole("button", { name: "New concept" }))
    await userEvent.click(await screen.findByRole("button", { name: "Show more images" }))
    expect(getLookSuggestion).toHaveBeenLastCalledWith(5, 1, 100)
    await userEvent.click(screen.getByRole("button", { name: "Create" }))
    expect(api.createLookConcept).toHaveBeenCalledWith(expect.objectContaining({ approvedIds: ["a", "b"] }))
  })

  it("adds a group to an existing concept", async () => {
    const api = setup()
    await userEvent.click(within(await group()).getByRole("button", { name: "Add to concept" }))
    await userEvent.selectOptions(await screen.findByLabelText("Concept"), "3")
    await userEvent.click(screen.getByRole("button", { name: "Add" }))
    expect(api.addConceptLook).toHaveBeenCalledWith(3, { suggestionId: 5, approvedIds: ["a", "b"], rejectedIds: [] })
  })

  it("starts images already rejected for the chosen concept unticked, and marks them", async () => {
    const api = setup({
      getLookConcept: vi.fn().mockResolvedValue({ ...concept, looks: [], rejectedIds: ["b"] }),
    })
    await userEvent.click(within(await group()).getByRole("button", { name: "Add to concept" }))
    await userEvent.selectOptions(await screen.findByLabelText("Concept"), "3")
    expect(await screen.findByRole("button", { name: "Include b.jpg" })).toHaveAttribute("aria-pressed", "false")
    expect(screen.getByText("rejected earlier")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Add" }))
    expect(api.addConceptLook).toHaveBeenCalledWith(3, { suggestionId: 5, approvedIds: ["a"], rejectedIds: ["b"] })
  })

  it("approves a rejected image again only when it is ticked", async () => {
    const api = setup({
      getLookConcept: vi.fn().mockResolvedValue({ ...concept, looks: [], rejectedIds: ["b"] }),
    })
    await userEvent.click(within(await group()).getByRole("button", { name: "Add to concept" }))
    await userEvent.selectOptions(await screen.findByLabelText("Concept"), "3")
    await userEvent.click(await screen.findByRole("button", { name: "Include b.jpg" }))
    await userEvent.click(screen.getByRole("button", { name: "Add" }))
    expect(api.addConceptLook).toHaveBeenCalledWith(3, { suggestionId: 5, approvedIds: ["a", "b"], rejectedIds: [] })
  })

  it("says the feature is off where the environment does not have it", async () => {
    setup({ listLookConcepts: vi.fn().mockRejectedValue(new LookConceptRequestError(404)) })
    expect(await screen.findByRole("alert")).toHaveTextContent("Concept looks are not enabled for this environment.")
  })

  it("says why a name was refused and stays", async () => {
    setup({ createLookConcept: vi.fn().mockRejectedValue(new LookConceptRequestError(409, "name_taken")) })
    await userEvent.click(within(await group()).getByRole("button", { name: "New concept" }))
    await userEvent.click(await screen.findByRole("button", { name: "Create" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("A concept of this kind already has that name.")
    expect(screen.getByRole("button", { name: "Create" })).toBeEnabled()
  })

  it("dismisses a group", async () => {
    const api = setup()
    await userEvent.click(within(await group()).getByRole("button", { name: "Dismiss" }))
    expect(api.dismissLookSuggestion).toHaveBeenCalledWith(5)
    await vi.waitFor(() => expect(screen.queryByRole("listitem", { name: "Suggestion 5" })).not.toBeInTheDocument())
  })
})
