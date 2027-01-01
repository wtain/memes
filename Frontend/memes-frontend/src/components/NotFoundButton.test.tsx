import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import NotFoundButton from "./NotFoundButton"
import { AuthContext, type AuthStatus } from "../auth/useAuth"
import { FeaturesContext } from "../features/useFeature"
import type { Stage } from "../features/visibility"
import { makeMockApi } from "../test/mockApi"

function renderAs(stage: Stage, status: AuthStatus) {
  return render(
    <FeaturesContext.Provider value={{ stage, capabilities: null, role: null, auth: null, status: "ready", reload: () => undefined }}>
      <AuthContext.Provider value={{ status, user: null, signIn: () => undefined, signOut: async () => undefined, refresh: async () => undefined }}>
        <NotFoundButton memesApi={makeMockApi()} searchId="s1" />
      </AuthContext.Provider>
    </FeaturesContext.Provider>,
  )
}

describe("NotFoundButton", () => {
  it("reports the search once and then says it is noted", async () => {
    const user = userEvent.setup()
    const api = makeMockApi()
    render(<NotFoundButton memesApi={api} searchId="s1" />)

    await user.click(screen.getByRole("button", { name: "I didn't find it" }))

    expect(api.reportNotFound).toHaveBeenCalledTimes(1)
    expect(api.reportNotFound).toHaveBeenCalledWith("s1")
    expect(await screen.findByRole("status")).toHaveTextContent("Noted")
    expect(screen.queryByRole("button", { name: "I didn't find it" })).not.toBeInTheDocument()
  })

  it("shows a failure and keeps the button so the press can be retried", async () => {
    const user = userEvent.setup()
    const api = makeMockApi({ reportNotFound: vi.fn().mockRejectedValue(new Error("down")) })
    render(<NotFoundButton memesApi={api} searchId="s1" />)

    await user.click(screen.getByRole("button", { name: "I didn't find it" }))

    expect(await screen.findByRole("status")).toHaveTextContent("Couldn't send, try again")
    expect(screen.getByRole("button", { name: "I didn't find it" })).toBeEnabled()
  })

  it("is not rendered for a guest on a prod build", () => {
    expect(renderAs("prod", "anonymous").container).toBeEmptyDOMElement()
  })

  it.each([["prod", "signedIn"], ["dev", "anonymous"]] as const)("is rendered on %s when %s", (stage, status) => {
    renderAs(stage, status)
    expect(screen.getByRole("button", { name: "I didn't find it" })).toBeInTheDocument()
  })

  it("starts again for a new search", async () => {
    const user = userEvent.setup()
    const api = makeMockApi()
    const { rerender } = render(<NotFoundButton key="s1" memesApi={api} searchId="s1" />)
    await user.click(screen.getByRole("button", { name: "I didn't find it" }))
    expect(await screen.findByRole("status")).toHaveTextContent("Noted")

    rerender(<NotFoundButton key="s2" memesApi={api} searchId="s2" />)

    expect(screen.getByRole("button", { name: "I didn't find it" })).toBeInTheDocument()
  })
})
