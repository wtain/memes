import { useContext } from "react"
import { screen } from "@testing-library/react"
import { useAuth } from "../auth/useAuth"
import { FeaturesContext, useFeature } from "../features/useFeature"
import { useI18n } from "../i18n/useI18n"
import { expectNoLatin, renderRussian } from "./russian"

const dom = (html: string) => {
  const root = document.createElement("div")
  root.innerHTML = html
  return root
}

describe("expectNoLatin", () => {
  it("accepts Russian text with the allowed names", () => {
    expectNoLatin(dom('<p title="Войти через Google">Мемы: 5 GIF, OCR, HTTPS</p><button>EN</button><i>Memes RU</i>'))
  })

  it.each([
    ["text", "<p>Привет <b>Home</b></p>"],
    ["mixed text", "<p>Привет world</p>"],
    ["aria-label", '<p aria-label="Loading">Да</p>'],
    ["title", '<p title="Copy">Да</p>'],
    ["alt", '<p>Да</p><img alt="Meme">'],
    ["placeholder", '<p>Да</p><input placeholder="Search">'],
  ])("rejects Latin %s", (_, html) => {
    expect(() => expectNoLatin(dom(html))).toThrow(/Latin text left/)
  })

  it("checks the container's own attributes", () => {
    const root = dom("Да")
    root.setAttribute("aria-label", "Main")
    expect(() => expectNoLatin(root)).toThrow(/Latin text left/)
  })

  it("adds the caller's words to the default list", () => {
    expectNoLatin(dom("<p>Мем из Reddit, OCR</p>"), ["Reddit"])
  })

  it("rejects a container with no Russian text, so an empty one cannot pass", () => {
    expect(() => expectNoLatin(dom(""))).toThrow(/no Russian text/)
  })
})

function Probe() {
  const { lang } = useI18n()
  const { stage, role } = useContext(FeaturesContext)
  const { status, user } = useAuth()
  const off = [useFeature("curator"), useFeature("comics"), useFeature("contribute"), useFeature("upload")]
  return <p data-testid="probe">{[lang, stage, role, status, user?.role, ...off].join(" ")}</p>
}

describe("renderRussian", () => {
  it("renders in Russian as a prod user, and keeps the providers on rerender", () => {
    const { rerender } = renderRussian(<Probe />)
    const expected = "ru prod user signedIn user false false false false"
    expect(screen.getByTestId("probe").textContent).toBe(expected)
    rerender(<Probe />)
    expect(screen.getByTestId("probe").textContent).toBe(expected)
  })

  it("takes another stage and caller", () => {
    renderRussian(<Probe />, { features: { stage: "dev" }, auth: { status: "anonymous", user: null } })
    expect(screen.getByTestId("probe").textContent).toBe("ru dev user anonymous  true true true true")
  })
})
