import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode } from "react"
import UploadPage from "./UploadPage"
import { ContributionRequestError } from "../api/errors"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { makeMockApi } from "../test/mockApi"
import type { UploadResponse } from "../types/generated/all"

const MB = 1024 * 1024

function features(stage: "dev" | "prod"): FeaturesValue {
  return { stage, capabilities: null, role: "contributor", auth: null, status: "ready", reload: () => undefined }
}

function image(name: string, size = 1000, type = "image/png"): File {
  const f = new File(["x"], name, { type })
  Object.defineProperty(f, "size", { value: size })
  return f
}

function answer(over: Partial<UploadResponse> = {}): UploadResponse {
  return { uploaded: [], failed: [], total_accepted: 0, total_failed: 0, ...over }
}

/** Every file of a request accepted, in order. */
function acceptAll(files: File[]): Promise<UploadResponse> {
  return Promise.resolve(answer({
    uploaded: files.map((f, index) => ({
      index, original_filename: f.name, saved_as: `${index}.png`, size_bytes: f.size, content_type: f.type, status: "accepted",
    })),
    total_accepted: files.length,
  }))
}

function setup(stage: "dev" | "prod", overrides: Parameters<typeof makeMockApi>[0] = {}) {
  const api = makeMockApi({
    uploadMemes: vi.fn().mockImplementation(acceptAll),
    uploadContributions: vi.fn().mockImplementation(acceptAll),
    ...overrides,
  })
  const { container } = render(
    <StrictMode>
      <FeaturesContext.Provider value={features(stage)}>
        <UploadPage memesApi={api} />
      </FeaturesContext.Provider>
    </StrictMode>,
  )
  const input = container.querySelector('input[type="file"]') as HTMLInputElement
  const pick = (files: File[]) => fireEvent.change(input, { target: { files } })
  return { api, pick, container }
}

async function send() {
  await userEvent.click(screen.getByRole("button", { name: /^Upload \d+ files?$/ }))
}

describe("UploadPage on prod (a contributor)", () => {
  it("says where the upload goes and posts to the contributions route", async () => {
    const { api, pick } = setup("prod")
    expect(screen.getByText("Your upload goes to the owner for review.")).toBeInTheDocument()
    pick([image("a.png"), image("b.png")])
    await send()
    await waitFor(() => expect(api.uploadContributions).toHaveBeenCalledTimes(1))
    expect(api.uploadMemes).not.toHaveBeenCalled()
    expect((api.uploadContributions as ReturnType<typeof vi.fn>).mock.calls[0][0]).toHaveLength(2)
  })

  it("shows a fixed text per file and never the server's reason or file name", async () => {
    const uploadContributions = vi.fn().mockResolvedValue(answer({
      uploaded: [
        { index: 0, original_filename: "server-a", saved_as: "x.png", size_bytes: 1, content_type: "image/png", status: "accepted", contribution_id: "c1" },
        { index: 1, original_filename: "server-b", saved_as: "b.png", size_bytes: 1, content_type: "image/png", status: "duplicate" },
      ],
      failed: [{ index: 2, original_filename: "server-c", reason: "Unsupported file extension: .evil<b>" }],
      total_accepted: 2, total_failed: 1,
    }))
    const { pick } = setup("prod", { uploadContributions })
    pick([image("cat.png"), image("dog.png"), image("odd.png")])
    await send()
    const results = await screen.findByRole("list", { name: "Upload results" })
    expect(within(results).getByText("cat.png").closest("li")).toHaveTextContent("Sent for review")
    expect(within(results).getByText("dog.png").closest("li")).toHaveTextContent("Already on the site")
    expect(within(results).getByText("odd.png").closest("li")).toHaveTextContent("Not a supported image")
    expect(screen.queryByText(/evil/)).not.toBeInTheDocument()
    expect(screen.queryByText(/server-/)).not.toBeInTheDocument()
  })

  it("maps a server size refusal of one file to the fixed too-large text", async () => {
    const uploadContributions = vi.fn().mockResolvedValue(answer({
      failed: [{ index: 0, original_filename: "a.png", reason: "File too large: more than 20971520 bytes (max 20971520)" }],
      total_failed: 1,
    }))
    const { pick } = setup("prod", { uploadContributions })
    pick([image("a.png")])
    await send()
    const results = await screen.findByRole("list", { name: "Upload results" })
    expect(within(results).getByText("a.png").closest("li")).toHaveTextContent("Larger than 20 MB")
    expect(screen.queryByText(/20971520/)).not.toBeInTheDocument()
  })

  it("sends 30 picked files as three requests of ten and reports every file", async () => {
    const { api, pick } = setup("prod")
    pick(Array.from({ length: 30 }, (_, i) => image(`m${i}.png`)))
    await send()
    await screen.findByRole("list", { name: "Upload results" })
    const calls = (api.uploadContributions as ReturnType<typeof vi.fn>).mock.calls
    expect(calls.map(c => c[0].length)).toEqual([10, 10, 10])
    expect(calls[1][0][0].name).toBe("m10.png")
    const results = screen.getByRole("list", { name: "Upload results" })
    expect(within(results).getAllByRole("listitem")).toHaveLength(30)
    expect(within(results).getByText("m29.png").closest("li")).toHaveTextContent("Sent for review")
  })

  it("keeps each request under the 45 MB body bound", async () => {
    const { api, pick } = setup("prod")
    pick([image("a.png", 18 * MB), image("b.png", 18 * MB), image("c.png", 18 * MB)])
    await send()
    await screen.findByRole("list", { name: "Upload results" })
    const calls = (api.uploadContributions as ReturnType<typeof vi.fn>).mock.calls
    expect(calls.map(c => c[0].map((f: File) => f.name))).toEqual([["a.png", "b.png"], ["c.png"]])
  })

  it("refuses a file over 20 MB before sending, with a fixed text", async () => {
    const { api, pick } = setup("prod")
    pick([image("big.png", 21 * MB), image("ok.png")])
    expect(screen.getByText("big.png: larger than 20 MB, it will not be sent.")).toBeInTheDocument()
    await send()
    await screen.findByRole("list", { name: "Upload results" })
    const sent = (api.uploadContributions as ReturnType<typeof vi.fn>).mock.calls[0][0] as File[]
    expect(sent.map(f => f.name)).toEqual(["ok.png"])
  })

  it.each([
    [new ContributionRequestError(429, "daily_cap"), "Daily upload limit reached. Try again tomorrow."],
    [new ContributionRequestError(429, "Too many requests, try again in a minute"), "Too many uploads in a short time. Try again in a minute."],
    [new ContributionRequestError(413), "This upload is too large. Try fewer files at a time."],
    [new ContributionRequestError(413, "too_large"), "This upload is too large. Try fewer files at a time."],
    [new ContributionRequestError(422, "too_many_files"), "Too many files in one upload. Try fewer files at a time."],
    [new ContributionRequestError(503, "inbox_unavailable"), "Uploads are not available right now. Try again later."],
    [new ContributionRequestError(503, "duplicate_check_unavailable"), "Uploads are not available right now. Try again later."],
    [new ContributionRequestError(507, "inbox_full"), "The upload inbox is full. Try again later."],
    [new ContributionRequestError(500, "inbox_write_failed"), "The files could not be stored. Try again later."],
    [new ContributionRequestError(409, "contributions_are_made_on_prod"), "Uploads for review are made on the public site."],
    [new ContributionRequestError(500, "<b>unheard of</b>"), "Upload failed. Try again later."],
    [new Error("network down"), "Upload failed. Try again later."],
  ])("shows a fixed text for a refused request (%s)", async (error, text) => {
    const { pick } = setup("prod", { uploadContributions: vi.fn().mockRejectedValue(error) })
    pick([image("a.png")])
    await send()
    expect(await screen.findByRole("alert")).toHaveTextContent(text)
    expect(screen.queryByText(/unheard|network down|Too many requests,/)).not.toBeInTheDocument()
  })

  it("keeps the results of sent requests and the unsent files when a later request is refused", async () => {
    const uploadContributions = vi.fn()
      .mockImplementationOnce(acceptAll)
      .mockRejectedValueOnce(new ContributionRequestError(429, "daily_cap"))
    const { pick } = setup("prod", { uploadContributions })
    pick(Array.from({ length: 15 }, (_, i) => image(`m${i}.png`)))
    await send()
    expect(await screen.findByRole("alert")).toHaveTextContent("Daily upload limit reached. Try again tomorrow.")
    const results = screen.getByRole("list", { name: "Upload results" })
    expect(within(results).getAllByRole("listitem")).toHaveLength(10)
    expect(screen.getByText("5 files were not sent. They are still in the list.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Upload 5 files" })).toBeInTheDocument()
  })
})

describe("UploadPage edge cases (final review)", () => {
  it("keeps a file the answer does not mention as 'not confirmed' and in the list", async () => {
    const uploadContributions = vi.fn().mockResolvedValue(answer({
      uploaded: [{ index: 0, original_filename: "a.png", saved_as: "x.png", size_bytes: 1, content_type: "image/png", status: "accepted" }],
      total_accepted: 1,
    }))
    const { pick } = setup("prod", { uploadContributions })
    pick([image("a.png"), image("b.png")])
    await send()
    const results = await screen.findByRole("list", { name: "Upload results" })
    expect(within(results).getByText("a.png").closest("li")).toHaveTextContent("Sent for review")
    expect(within(results).getByText("b.png").closest("li")).toHaveTextContent("Not confirmed, try again")
    expect(screen.getByRole("button", { name: "Upload 1 file" })).toBeInTheDocument()
    expect(screen.getByRole("status")).toHaveTextContent("1 not confirmed, still in the list")
  })

  it("announces the summary in a polite live region", async () => {
    const { pick } = setup("prod")
    pick([image("a.png")])
    await send()
    expect(await screen.findByRole("status")).toHaveTextContent("1 sent for review")
  })

  it("freezes the selection while a request is out: Remove, Clear all and drops do nothing", async () => {
    let finish: () => void = () => undefined
    const uploadContributions = vi.fn().mockImplementation((files: File[]) => new Promise<UploadResponse>(resolve => {
      finish = () => void acceptAll(files).then(resolve)
    }))
    const { pick, container } = setup("prod", { uploadContributions })
    pick([image("a.png"), image("b.png")])
    await send()
    await waitFor(() => expect(uploadContributions).toHaveBeenCalledTimes(1))
    for (const remove of screen.getAllByRole("button", { name: "Remove" })) expect(remove).toBeDisabled()
    expect(screen.getByRole("button", { name: "Clear all" })).toBeDisabled()
    const zone = container.querySelector('[aria-disabled="true"]') as HTMLElement
    expect(zone).not.toBeNull()
    fireEvent.drop(zone, { dataTransfer: { files: [image("late.png")] } })
    expect(screen.queryByText("late.png")).not.toBeInTheDocument()
    finish()
    const results = await screen.findByRole("list", { name: "Upload results" })
    expect(within(results).getAllByRole("listitem")).toHaveLength(2)
    expect(screen.queryByRole("button", { name: /^Upload \d+ files?$/ })).not.toBeInTheDocument()
  })
})

describe("UploadPage after an upload", () => {
  // A real input's FileList is live: resetting `value` (so the same file can be picked again) empties it.
  function pickLive(input: HTMLInputElement, files: File[]) {
    const live = [...files]
    Object.defineProperty(input, "files", { configurable: true, get: () => live })
    Object.defineProperty(input, "value", { configurable: true, get: () => "", set: () => { live.length = 0 } })
    fireEvent.change(input)
  }

  it("takes a new selection without a reload", async () => {
    const { container } = setup("prod")
    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    pickLive(input, [image("a.png")])
    await send()
    await screen.findByRole("list", { name: "Upload results" })
    pickLive(input, [image("b.png")])
    expect(await screen.findByRole("button", { name: "Upload 1 file" })).toBeInTheDocument()
    expect(screen.getByText("b.png")).toBeInTheDocument()
  })
})

describe("UploadPage when the server stored a file under its real extension", () => {
  it("says so on that file's row only", async () => {
    const uploadContributions = vi.fn().mockResolvedValue(answer({
      uploaded: [
        { index: 0, original_filename: "a.jpg", saved_as: "1.webp", size_bytes: 1, content_type: "image/webp", status: "accepted" },
        { index: 1, original_filename: "b.JPEG", saved_as: "2.jpg", size_bytes: 1, content_type: "image/jpeg", status: "accepted" },
      ],
    }))
    const { pick } = setup("prod", { uploadContributions })
    pick([image("a.jpg"), image("b.JPEG")])
    await send()
    const results = await screen.findByRole("list", { name: "Upload results" })
    const [a, b] = within(results).getAllByRole("listitem")
    expect(a).toHaveTextContent("Saved as .webp: the file was not really a .jpg")
    expect(b).not.toHaveTextContent("Saved as")
  })
})

describe("UploadPage on dev", () => {
  it("posts to the dev upload route in one request and has no review wording", async () => {
    const { api, pick } = setup("dev")
    expect(screen.queryByText("Your upload goes to the owner for review.")).not.toBeInTheDocument()
    pick(Array.from({ length: 30 }, (_, i) => image(`m${i}.png`)))
    await send()
    await screen.findByRole("list", { name: "Upload results" })
    expect(api.uploadContributions).not.toHaveBeenCalled()
    expect((api.uploadMemes as ReturnType<typeof vi.fn>).mock.calls.map(c => c[0].length)).toEqual([30])
    const results = screen.getByRole("list", { name: "Upload results" })
    expect(within(results).getByText("m0.png").closest("li")).toHaveTextContent("Uploaded")
  })
})
