import { render, screen, fireEvent } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { describe, expect, it, vi } from "vitest"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { AuthContext, type AuthStatus, type AuthValue } from "../auth/useAuth"
import SignInPage from "./SignInPage"

function setup(url: string, status: AuthStatus = "anonymous", signIn = vi.fn(), guestAccess = false) {
  const features: FeaturesValue = {
    stage: "prod", capabilities: null, role: null, status: "ready", reload: () => undefined,
    auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess },
  }
  const value: AuthValue = {
    status, user: status === "signedIn" ? { displayName: "A", role: "user" } : null,
    signIn, signOut: async () => undefined, refresh: async () => undefined,
  }
  render(
    <FeaturesContext.Provider value={features}><AuthContext.Provider value={value}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/signin" element={<SignInPage />} />
          <Route path="/" element={<div>home</div>} />
          <Route path="/search" element={<div>search</div>} />
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider></FeaturesContext.Provider>,
  )
  return signIn
}

describe("SignInPage", () => {
  it("shows the heading, the invitation hint and the button", () => {
    setup("/signin")
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument()
    expect(screen.getByText("Private meme search. Access is by invitation only.")).toBeInTheDocument()
    expect(screen.getByTestId("signin_google")).toHaveTextContent("Sign in with Google")
  })

  it("offers no way in without an account when guest access is off", () => {
    setup("/signin?next=%2Fsearch")
    expect(screen.queryByRole("link", { name: "Continue without signing in" })).not.toBeInTheDocument()
  })

  it.each([false, true])("links to the About page (guest access %s)", guestAccess => {
    setup("/signin", "anonymous", vi.fn(), guestAccess)
    expect(screen.getByRole("link", { name: "About" })).toHaveAttribute("href", "/about")
  })

  describe("with guest access", () => {
    const guest = (url: string) => setup(url, "anonymous", vi.fn(), true)

    it("says that browsing is open instead of the invitation line", () => {
      guest("/signin")
      expect(screen.getByText("Browsing is open to everyone. Accounts are by invitation only.")).toBeInTheDocument()
      expect(screen.queryByText(/Private meme search/)).not.toBeInTheDocument()
      expect(screen.getByTestId("signin_google")).toBeInTheDocument()
    })

    it("continues to next without signing in", () => {
      guest("/signin?next=%2Fsearch%3Fq%3Dcat")
      const link = screen.getByRole("link", { name: "Continue without signing in" })
      expect(link).toHaveAttribute("href", "/search?q=cat")
      fireEvent.click(link)
      expect(screen.getByText("search")).toBeInTheDocument()
    })

    it("continues to / for an unsafe next", () => {
      guest("/signin?next=%2F%2Fevil.example")
      expect(screen.getByRole("link", { name: "Continue without signing in" })).toHaveAttribute("href", "/")
    })
  })

  it("shows no message without an error", () => {
    setup("/signin")
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("explains not_invited", () => {
    setup("/signin?error=not_invited")
    expect(screen.getByRole("alert")).toHaveTextContent("This account is not invited.")
  })

  it("explains refused without blaming the invite", () => {
    setup("/signin?error=refused")
    expect(screen.getByRole("alert")).toHaveTextContent("Sign-in was refused.")
  })

  it("shows the generic failure for any other error value", () => {
    setup("/signin?error=whatever")
    expect(screen.getByRole("alert")).toHaveTextContent("Sign-in failed. Try again.")
  })

  it("calls signIn with the sanitised next", () => {
    const signIn = setup("/signin?next=%2Fsearch%3Fq%3Dcat")
    fireEvent.click(screen.getByTestId("signin_google"))
    expect(signIn).toHaveBeenCalledWith("/search?q=cat")
  })

  it("replaces an unsafe next by /", () => {
    const signIn = setup("/signin?next=%2F%2Fevil.example")
    fireEvent.click(screen.getByTestId("signin_google"))
    expect(signIn).toHaveBeenCalledWith("/")
  })

  it("sends a signed-in visitor to the safe next", () => {
    setup("/signin?next=%2Fsearch", "signedIn")
    expect(screen.getByText("search")).toBeInTheDocument()
  })

  it("sends a signed-in visitor with an evil next to /", () => {
    setup("/signin?next=%2F%2Fevil.example", "signedIn")
    expect(screen.getByText("home")).toBeInTheDocument()
  })

  it("shows the spinner instead of the button while the caller is loading", () => {
    setup("/signin", "loading")
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument()
    expect(screen.queryByTestId("signin_google")).not.toBeInTheDocument()
  })
})
