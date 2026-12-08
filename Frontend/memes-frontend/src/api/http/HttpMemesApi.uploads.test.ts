import { HttpMemesApi } from "./HttpMemesApi"
import { ContributionRequestError } from "../errors"

const api = new HttpMemesApi("http://backend")

const ANSWER = { uploaded: [], failed: [], total_accepted: 0, total_failed: 0 }

function stubFetch(result: { ok: boolean; status: number; body?: unknown; notJson?: boolean }) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: result.ok,
    status: result.status,
    json: async () => {
      if (result.notJson) throw new SyntaxError("Unexpected token <")
      return result.body
    },
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

const file = (name: string) => new File(["x"], name, { type: "image/png" })

describe("uploads API", () => {
  it("dev upload posts the files to /api/uploads", async () => {
    const fetchMock = stubFetch({ ok: true, status: 200, body: ANSWER })
    expect(await api.uploadMemes([file("a.png")])).toEqual(ANSWER)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/uploads")
    expect(init.method).toBe("POST")
  })

  it("a contributor's upload posts every file as a `files` part to /api/contributions/uploads", async () => {
    const fetchMock = stubFetch({ ok: true, status: 200, body: ANSWER })
    expect(await api.uploadContributions([file("a.png"), file("b.png")])).toEqual(ANSWER)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/contributions/uploads")
    expect(init.method).toBe("POST")
    expect((init.body as FormData).getAll("files")).toHaveLength(2)
  })

  it("a refusal throws ContributionRequestError with the status and the code only", async () => {
    stubFetch({ ok: false, status: 507, body: { detail: "inbox_full" } })
    const error = await api.uploadContributions([file("a.png")]).catch(e => e)
    expect(error).toBeInstanceOf(ContributionRequestError)
    expect(error.status).toBe(507)
    expect(error.code).toBe("inbox_full")
  })

  it("the edge's bare 413 (no JSON body) is a ContributionRequestError without a code", async () => {
    stubFetch({ ok: false, status: 413, notJson: true })
    const error = await api.uploadContributions([file("a.png")]).catch(e => e)
    expect(error).toBeInstanceOf(ContributionRequestError)
    expect(error.status).toBe(413)
    expect(error.code).toBeUndefined()
  })
})
