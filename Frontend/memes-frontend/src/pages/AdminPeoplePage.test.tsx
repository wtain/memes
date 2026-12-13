import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import AdminPeoplePage from "./AdminPeoplePage"
import { PeopleRequestError } from "../api/errors"
import { AuthContext, type AuthValue } from "../auth/useAuth"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { FeatureRouteGuard } from "../features/FeaturesProvider"
import { makeMockApi } from "../test/mockApi"
import type { PeopleInvite, PeopleUser } from "../types/generated/all"

function person(over: Partial<PeopleUser> = {}): PeopleUser {
  return { id: "u1", displayName: "Ann", email: "ann@example.com", role: "user", status: "active", lastLoginAt: "2026-12-01T10:00:00Z", isSelf: false, ...over }
}
function invite(over: Partial<PeopleInvite> = {}): PeopleInvite {
  return { id: "i1", email: "new@example.com", role: "contributor", state: "open", createdAt: "2026-12-02T10:00:00Z", expiresAt: "2026-12-09T10:00:00Z", ...over }
}

const USERS: PeopleUser[] = [
  person({ id: "u-admin", displayName: "Root", email: "root@example.com", role: "admin", isSelf: true }),
  person({ id: "u-contrib", displayName: "Cora", email: "cora@example.com", role: "contributor" }),
  person({ id: "u-user", displayName: "Ann", email: "ann@example.com", role: "user", lastLoginAt: null }),
  person({ id: "u-off", displayName: "Dave", email: "dave@example.com", role: "user", status: "disabled" }),
]

function auth(displayName: string): AuthValue {
  return {
    status: "signedIn", user: { displayName, role: "admin" },
    signIn: () => undefined, signOut: async () => undefined, refresh: async () => undefined,
  }
}

function features(stage: "dev" | "prod", managePeople = true): FeaturesValue {
  return {
    stage, capabilities: stage === "prod" ? ({ managePeople } as FeaturesValue["capabilities"]) : null,
    role: null, auth: null, status: "ready", reload: () => undefined,
  }
}

function setup(overrides: Parameters<typeof makeMockApi>[0] = {}, stage: "dev" | "prod" = "prod", me = "Root") {
  const api = makeMockApi({
    listPeopleUsers: vi.fn().mockResolvedValue({ users: USERS }),
    listPeopleInvites: vi.fn().mockResolvedValue({ invites: [invite(), invite({ id: "i2", email: "old@example.com", state: "expired" })] }),
    ...overrides,
  })
  render(
    <FeaturesContext.Provider value={features(stage)}>
      <AuthContext.Provider value={auth(me)}>
        <MemoryRouter><AdminPeoplePage memesApi={api} /></MemoryRouter>
      </AuthContext.Provider>
    </FeaturesContext.Provider>,
  )
  return api
}

async function rowOf(name: string) {
  const cell = await screen.findByText(name)
  return cell.closest("tr") as HTMLElement
}

describe("AdminPeoplePage", () => {
  it("lists every person with name, email, role, status and last login", async () => {
    setup()
    const ann = await rowOf("Ann")
    expect(within(ann).getByText("ann@example.com")).toBeInTheDocument()
    expect(within(ann).getByRole("combobox", { name: /Role of Ann/ })).toHaveValue("user")
    expect(within(ann).getByText("active")).toBeInTheDocument()
    expect(within(ann).getByText("never")).toBeInTheDocument()
    expect(within(await rowOf("Cora")).getByRole("combobox", { name: /Role of Cora/ })).toHaveValue("contributor")
    expect(within(await rowOf("Root")).getByRole("combobox", { name: /Role of Root/ })).toHaveValue("admin")
    expect(within(await rowOf("Dave")).getByText("disabled")).toBeInTheDocument()
    expect(within(await rowOf("Dave")).getByRole("button", { name: /^Enable/ })).toBeInTheDocument()
    expect(within(ann).getByRole("button", { name: /^Disable/ })).toBeInTheDocument()
    expect(within(ann).getByRole("button", { name: /^Sign out everywhere/ })).toBeInTheDocument()
  })

  it("lists open and past invites, with Revoke only for open ones", async () => {
    const user = userEvent.setup()
    const api = setup()
    const open = (await screen.findByText("new@example.com")).closest("tr") as HTMLElement
    expect(within(open).getByText("open")).toBeInTheDocument()
    const past = (await screen.findByText("old@example.com")).closest("tr") as HTMLElement
    expect(within(past).getByText("expired")).toBeInTheDocument()
    expect(within(past).queryByRole("button", { name: /Revoke/ })).toBeNull()
    await user.click(within(open).getByRole("button", { name: /^Revoke/ }))
    await waitFor(() => expect(api.revokePeopleInvite).toHaveBeenCalledWith("i1"))
  })

  it("changes a role, disables, enables and signs out everywhere", async () => {
    const user = userEvent.setup()
    const api = setup()
    const ann = await rowOf("Ann")
    await user.selectOptions(within(ann).getByRole("combobox", { name: /Role of Ann/ }), "contributor")
    await waitFor(() => expect(api.changePersonRole).toHaveBeenCalledWith("u-user", "contributor"))
    await user.click(within(ann).getByRole("button", { name: /^Disable/ }))
    await waitFor(() => expect(api.disablePerson).toHaveBeenCalledWith("u-user"))
    await user.click(within(ann).getByRole("button", { name: /^Sign out everywhere/ }))
    await waitFor(() => expect(api.revokePersonSessions).toHaveBeenCalledWith("u-user"))
    await user.click(within(await rowOf("Dave")).getByRole("button", { name: /^Enable/ }))
    await waitFor(() => expect(api.enablePerson).toHaveBeenCalledWith("u-off"))
  })

  it("creates an invite with a lower-cased email and shows the link and the sentence to copy", async () => {
    const user = userEvent.setup()
    const api = setup()
    await screen.findByText("Ann")
    await user.type(screen.getByLabelText("Email"), "  New.Person@Example.COM ")
    await user.selectOptions(screen.getByLabelText("Role"), "admin")
    await user.click(screen.getByRole("button", { name: "Create invite" }))
    await waitFor(() => expect(api.createPeopleInvite).toHaveBeenCalledWith({ email: "new.person@example.com", role: "admin" }))
    const origin = window.location.origin
    expect(await screen.findByText(`Sign in with this Google account at ${origin}`)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: `${origin}/signin` })).toHaveAttribute("href", `${origin}/signin`)
  })

  it.each([
    [409, "self", "You cannot change your own access."],
    [409, "last_admin", "At least one admin must stay active."],
    [409, "invite_exists", "This email already has an open invite."],
    [409, "user_exists", "This email already has an account."],
    [404, "not_found", "It was already changed; the list has been reloaded."],
    [422, "bad_email", "This email is not valid."],
    [422, undefined, "Something went wrong."],
    [500, "secret server text", "Something went wrong."],
  ])("maps %s %s to a fixed message", async (status, code, message) => {
    const user = userEvent.setup()
    const error = new PeopleRequestError(status, code)
    setup({ disablePerson: vi.fn().mockRejectedValue(error) })
    await user.click(within(await rowOf("Ann")).getByRole("button", { name: /^Disable/ }))
    expect(await screen.findByRole("alert")).toHaveTextContent(message)
    if (code === "secret server text") expect(screen.getByRole("alert")).not.toHaveTextContent("secret")
  })

  it("shows the invite error from a failed create", async () => {
    const user = userEvent.setup()
    setup({ createPeopleInvite: vi.fn().mockRejectedValue(new PeopleRequestError(409, "invite_exists")) })
    await screen.findByText("Ann")
    await user.type(screen.getByLabelText("Email"), "a@b.c")
    await user.click(screen.getByRole("button", { name: "Create invite" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("This email already has an open invite.")
  })

  it("disables the role select and Disable on the own row, with the reason", async () => {
    setup({}, "prod", "Root")
    const root = await rowOf("Root")
    const select = within(root).getByRole("combobox", { name: /Role of Root/ })
    const disable = within(root).getByRole("button", { name: /^Disable/ })
    expect(select).toBeDisabled()
    expect(disable).toBeDisabled()
    expect(select).toHaveAttribute("title", "You cannot change your own access.")
    expect(disable).toHaveAttribute("title", "You cannot change your own access.")
    expect(within(root).getByText("You cannot change your own access.")).toBeInTheDocument()
    expect(within(await rowOf("Ann")).getByRole("combobox", { name: /Role of Ann/ })).toBeEnabled()
  })

  it("locks only the row the server marks, not another person with the same name", async () => {
    setup({
      listPeopleUsers: vi.fn().mockResolvedValue({
        users: [
          person({ id: "u-admin", displayName: "Sam", email: "a@example.com", role: "admin", isSelf: true }),
          person({ id: "u-twin", displayName: "Sam", email: "b@example.com", role: "contributor" }),
        ],
      }),
    }, "prod", "Sam")
    const own = (await screen.findByText("a@example.com")).closest("tr") as HTMLElement
    const twin = (await screen.findByText("b@example.com")).closest("tr") as HTMLElement
    expect(within(own).getByRole("button", { name: /^Disable/ })).toBeDisabled()
    expect(within(twin).getByRole("button", { name: /^Disable/ })).toBeEnabled()
    expect(within(twin).getByRole("combobox")).toBeEnabled()
  })

  it("is read-only on a dev build, with the note and no action buttons", async () => {
    setup({}, "dev", "Local admin")
    expect(await screen.findByText("People are managed on prod.")).toBeInTheDocument()
    const ann = await rowOf("Ann")
    expect(within(ann).getByText("ann@example.com")).toBeInTheDocument()
    expect(within(ann).queryByRole("combobox")).toBeNull()
    expect(within(ann).getByText("user")).toBeInTheDocument()
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.queryByLabelText("Email")).toBeNull()
  })

  it("shows a fixed message when the lists fail to load", async () => {
    setup({ listPeopleUsers: vi.fn().mockRejectedValue(new PeopleRequestError(500)) })
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.")
  })
})

describe("route guard for /admin/people", () => {
  function renderGuarded(value: FeaturesValue) {
    render(
      <FeaturesContext.Provider value={value}>
        <MemoryRouter initialEntries={["/admin/people"]}>
          <FeatureRouteGuard>
            <Routes>
              <Route path="/" element={<div>home</div>} />
              <Route path="/admin/people" element={<div>people-page</div>} />
            </Routes>
          </FeatureRouteGuard>
        </MemoryRouter>
      </FeaturesContext.Provider>,
    )
  }

  it("redirects to Home on prod when managePeople is not true", () => {
    renderGuarded(features("prod", false))
    expect(screen.getByText("home")).toBeInTheDocument()
  })

  it("redirects to Home on prod when the key is missing", () => {
    renderGuarded({ ...features("prod"), capabilities: {} as FeaturesValue["capabilities"] })
    expect(screen.getByText("home")).toBeInTheDocument()
  })

  it("shows the page on prod when managePeople is true", () => {
    renderGuarded(features("prod", true))
    expect(screen.getByText("people-page")).toBeInTheDocument()
  })
})
