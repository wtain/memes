import { HttpMemesApi } from "./HttpMemesApi"
import { PeopleRequestError } from "../errors"

const api = new HttpMemesApi("http://backend")

function stubFetch(result: { ok: boolean; status: number; body?: unknown }) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: result.ok, status: result.status, json: async () => result.body,
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

function headersOf(init: RequestInit | undefined): Record<string, string> {
  return (init?.headers ?? {}) as Record<string, string>
}

describe("people API", () => {
  it("lists users with a GET and no Authorization header", async () => {
    const body = { users: [] }
    const fetchMock = stubFetch({ ok: true, status: 200, body })
    expect(await api.listPeopleUsers()).toEqual(body)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/people/users")
    expect(init?.method ?? "GET").toBe("GET")
    expect(Object.keys(headersOf(init)).map(k => k.toLowerCase())).not.toContain("authorization")
  })

  it("lists invites", async () => {
    const fetchMock = stubFetch({ ok: true, status: 200, body: { invites: [] } })
    expect(await api.listPeopleInvites()).toEqual({ invites: [] })
    expect(fetchMock.mock.calls[0][0]).toBe("http://backend/api/people/invites")
  })

  it("creates an invite with a JSON POST", async () => {
    const invite = { id: "i1", email: "a@b.c", role: "user", state: "open", createdAt: null, expiresAt: "x" }
    const fetchMock = stubFetch({ ok: true, status: 201, body: invite })
    expect(await api.createPeopleInvite({ email: "a@b.c", role: "user" })).toEqual(invite)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/people/invites")
    expect(init?.method).toBe("POST")
    expect(headersOf(init)["Content-Type"]).toBe("application/json")
    expect(JSON.parse(init?.body as string)).toEqual({ email: "a@b.c", role: "user" })
  })

  it("revokes an invite (204, no body)", async () => {
    const fetchMock = stubFetch({ ok: true, status: 204 })
    await api.revokePeopleInvite("i 1")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/people/invites/i%201/revoke")
    expect(init?.method).toBe("POST")
  })

  it("changes a role", async () => {
    const fetchMock = stubFetch({ ok: true, status: 200, body: { id: "u1" } })
    await api.changePersonRole("u1", "admin")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://backend/api/people/users/u1/role")
    expect(init?.method).toBe("POST")
    expect(JSON.parse(init?.body as string)).toEqual({ role: "admin" })
  })

  it.each([
    ["disablePerson", "disable"],
    ["enablePerson", "enable"],
    ["revokePersonSessions", "revoke-sessions"],
  ] as const)("%s posts to /%s", async (method, tail) => {
    const fetchMock = stubFetch({ ok: true, status: 200, body: { revoked: 2 } })
    await api[method]("u1")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(`http://backend/api/people/users/u1/${tail}`)
    expect(init?.method).toBe("POST")
  })

  it("throws a PeopleRequestError with the status and the reason code", async () => {
    stubFetch({ ok: false, status: 409, body: { detail: "last_admin" } })
    await expect(api.disablePerson("u1")).rejects.toMatchObject({ name: "PeopleRequestError", status: 409, code: "last_admin" })
    await expect(api.disablePerson("u1")).rejects.toBeInstanceOf(PeopleRequestError)
  })

  it("keeps no code when the body has none (422 list) and never echoes input", async () => {
    stubFetch({ ok: false, status: 422, body: { detail: [{ msg: "x", input: "secret@x.y" }] } })
    const error = await api.createPeopleInvite({ email: "a", role: "user" }).catch((e: unknown) => e)
    expect(error).toMatchObject({ status: 422, code: undefined })
    expect(String((error as Error).message)).not.toContain("secret")
  })
})
