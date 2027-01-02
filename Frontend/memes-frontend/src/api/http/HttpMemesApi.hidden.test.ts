import { HttpMemesApi } from "./HttpMemesApi"
import { HiddenRequestError } from "../errors"

const api = new HttpMemesApi("http://backend")

function stubFetch(result: { ok: boolean; status: number; body?: unknown }) {
  const fetchMock = vi.fn().mockResolvedValue({ ok: result.ok, status: result.status, json: async () => result.body })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

describe("hidden memes API", () => {
  it("hides with a JSON POST of the note", async () => {
    const fetchMock = stubFetch({ ok: true, status: 204 })
    await api.hideMeme("a b", "asked")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/images/meme/a%20b/hide")
    expect(init?.method).toBe("POST")
    expect(JSON.parse(init?.body as string)).toEqual({ note: "asked" })
  })

  it("unhides with a POST", async () => {
    const fetchMock = stubFetch({ ok: true, status: 204 })
    await api.unhideMeme("i1")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/images/meme/i1/unhide")
    expect(init?.method).toBe("POST")
  })

  it("lists, passing the cursor", async () => {
    const page = { items: [], nextCursor: null }
    const fetchMock = stubFetch({ ok: true, status: 200, body: page })
    expect(await api.listHiddenMemes()).toEqual(page)
    await api.listHiddenMemes("a+/=")
    expect(fetchMock.mock.calls[0][0]).toBe("http://backend/api/hidden-images")
    expect(fetchMock.mock.calls[1][0]).toBe("http://backend/api/hidden-images?cursor=a%2B%2F%3D")
  })

  it.each([
    ["hide", () => api.hideMeme("i", null)],
    ["unhide", () => api.unhideMeme("i")],
    ["list", () => api.listHiddenMemes()],
  ])("%s throws HiddenRequestError on a refusal", async (_name, call) => {
    stubFetch({ ok: false, status: 409, body: { detail: "memes_are_hidden_on_prod" } })
    await expect(call()).rejects.toBeInstanceOf(HiddenRequestError)
  })
})
