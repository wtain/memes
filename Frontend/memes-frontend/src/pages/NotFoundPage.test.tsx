import { render, screen } from "@testing-library/react"
import { StrictMode } from "react"
import { RouterProvider } from "react-router-dom"
import { MemoryRouter } from "react-router-dom"
import { expectNoLatin, renderRussian } from "../test/russian"
import NotFoundPage from "./NotFoundPage"

afterEach(() => window.history.pushState({}, "", "/"))

// The first case loads the whole router.
describe("an unknown address", { timeout: 30_000 }, () => {
  it.each(["/history", "/memes/m1/extra"])("says the page was not found at %s, with the header", async path => {
    window.history.pushState({}, "", path)
    vi.resetModules()
    const [{ router }, { AuthProvider }, { FeaturesProvider }] = await Promise.all([
      import("../app/router"), import("../auth/AuthProvider"), import("../features/FeaturesProvider"),
    ])
    render(
      <StrictMode>
        <FeaturesProvider><AuthProvider><RouterProvider router={router} /></AuthProvider></FeaturesProvider>
      </StrictMode>,
    )

    expect(await screen.findByText("Page not found")).toBeInTheDocument()
    expect(screen.getByRole("navigation")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Go to Home" })).toHaveAttribute("href", "/")
    expect(screen.queryByText(/Unexpected Application Error/)).not.toBeInTheDocument()
    expect(window.location.pathname).toBe(path)
  })

  it("is in Russian", () => {
    const { container } = renderRussian(<MemoryRouter><NotFoundPage /></MemoryRouter>)
    expect(screen.getByText("Страница не найдена")).toBeInTheDocument()
    expectNoLatin(container)
  })
})
