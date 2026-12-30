import { MemeNotFoundError, TooManyRequestsError } from "../errors"
import { HttpMemesApi } from "./HttpMemesApi"

const api = new HttpMemesApi("http://backend")

afterEach(() => vi.unstubAllGlobals())

const answer = (status: number) =>
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status, json: async () => ({}) }))

const READS: [string, () => Promise<unknown>][] = [
  ["searchMemes", () => api.searchMemes({ query: "cat" })],
  ["getRecommendations", () => api.getRecommendations("cat")],
  ["getTrendingMemes", () => api.getTrendingMemes()],
  ["getMeme", () => api.getMeme("m1")],
  ["similarMemes", () => api.similarMemes("m1")],
  ["listConcepts", () => api.listConcepts()],
  ["getConcept", () => api.getConcept(1)],
  ["getTopImagesForConcept", () => api.getTopImagesForConcept(1)],
]

describe("a refused read", () => {
  it.each(READS)("%s throws TooManyRequestsError on a 429 only", async (_, read) => {
    answer(429)
    await expect(read()).rejects.toBeInstanceOf(TooManyRequestsError)
    for (const status of [400, 401, 404, 500, 503]) {
      answer(status)
      await expect(read(), String(status)).rejects.not.toBeInstanceOf(TooManyRequestsError)
    }
  })
})

describe("a meme the server does not have", () => {
  it.each([404, 422])("getMeme throws MemeNotFoundError on a %i", async status => {
    answer(status)
    await expect(api.getMeme("m1")).rejects.toBeInstanceOf(MemeNotFoundError)
  })

  it("another failure of getMeme is not 'not found'", async () => {
    answer(500)
    await expect(api.getMeme("m1")).rejects.not.toBeInstanceOf(MemeNotFoundError)
  })
})
