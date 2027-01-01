import { screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import SignInPage from "../pages/SignInPage"
import { chooseLanguage } from "../test/chooseLanguage"
import { expectNoLatin, renderRussian } from "../test/russian"
import { AuthGate } from "./AuthGate"

beforeEach(() => localStorage.clear())

const signIn = (url: string, status: "anonymous" | "loading" = "anonymous") =>
  renderRussian(<MemoryRouter initialEntries={[url]}><SignInPage /></MemoryRouter>, { auth: { status, user: null } })

const corner = () => screen.getByRole("group", { name: /Язык|Language/ }).parentElement

describe("sign-in screen in Russian", () => {
  it.each([
    ["/signin", null],
    ["/signin?error=not_invited", "Этот аккаунт не приглашён."],
    ["/signin?error=refused", "Вход отклонён."],
    ["/signin?error=x", "Не удалось войти. Попробуйте ещё раз."],
  ])("%s has no English text", (url, alert) => {
    const { container } = signIn(url)
    expect(screen.getByRole("heading", { name: "Вход" })).toBeInTheDocument()
    expect(screen.getByTestId("signin_google")).toHaveTextContent("Войти через Google")
    expect(screen.queryByRole("alert")?.textContent ?? null).toBe(alert)
    expectNoLatin(container)
  })

  it("has no English text with guest access", () => {
    const { container } = renderRussian(
      <MemoryRouter initialEntries={["/signin"]}><SignInPage /></MemoryRouter>,
      {
        auth: { status: "anonymous", user: null },
        features: { auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess: true } },
      },
    )
    expect(screen.getByText("Смотреть мемы может каждый. Аккаунты только по приглашению.")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Продолжить без входа" })).toBeInTheDocument()
    expectNoLatin(container)
  })

  it("shows the switch in a corner, and it switches the screen", () => {
    signIn("/signin")
    expect(corner()).toHaveClass("absolute", "right-4", "top-4")
    chooseLanguage("English")
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument()
  })

  it("names the loading spinner in Russian", () => {
    const { container } = signIn("/signin", "loading")
    expect(screen.getByRole("status", { name: "Загрузка" })).toBeInTheDocument()
    expectNoLatin(container)
  })
})

describe("unreachable screen in Russian", () => {
  it("has no English text and shows the switch in a corner", () => {
    const { container } = renderRussian(
      <MemoryRouter><AuthGate><div>app</div></AuthGate></MemoryRouter>,
      { features: { status: "failed", auth: null } },
    )
    expect(screen.getByText("Не удаётся связаться с сервером.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Попробовать снова" })).toBeInTheDocument()
    expect(corner()).toHaveClass("absolute", "right-4", "top-4")
    expectNoLatin(container)
  })
})
