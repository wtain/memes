import { render, type RenderResult } from "@testing-library/react"
import { StrictMode, type ReactElement, type ReactNode } from "react"
import { AuthContext, type AuthValue } from "../auth/useAuth"
import { FeaturesContext, type FeaturesValue } from "../features/useFeature"
import { I18nProvider } from "../i18n/I18nProvider"

/** A signed-in user on a prod build: curator, comics, contribute and upload controls are off. */
const PROD_USER: FeaturesValue = {
  stage: "prod", capabilities: null, role: "user",
  auth: { googleWebClientId: null, anonymousAccess: "closed" },
  status: "ready", reload: () => undefined,
}

const SIGNED_IN: AuthValue = {
  status: "signedIn", user: { displayName: "Мария", role: "user" },
  signIn: () => undefined, signOut: async () => undefined, refresh: async () => undefined,
}

type Options = {
  features?: Partial<FeaturesValue>
  auth?: Partial<AuthValue>
}

/**
 * Renders in Russian as an ordinary user. The router (and ToastProvider, API mocks) stays with the
 * caller. `rerender` keeps the providers.
 */
export function renderRussian(ui: ReactElement, { features, auth }: Options = {}): RenderResult {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <StrictMode>
        <I18nProvider initialLang="ru">
          <FeaturesContext.Provider value={{ ...PROD_USER, ...features }}>
            <AuthContext.Provider value={{ ...SIGNED_IN, ...auth }}>{children}</AuthContext.Provider>
          </FeaturesContext.Provider>
        </I18nProvider>
      </StrictMode>
    )
  }
  return render(ui, { wrapper: Wrapper })
}

/** Latin words that are the same in Russian: product and format names, and the language switch. */
const ALLOWED = ["Memes", "OCR", "Google", "EN", "RU", "GIF", "HTTPS"]
const ATTRIBUTES = ["aria-label", "title", "alt", "placeholder"]

/** Every piece of text a user can see or hear inside `root`, the root's own attributes included. */
function userText(root: HTMLElement): { where: string; text: string }[] {
  const found: { where: string; text: string }[] = []
  for (const element of [root, ...root.querySelectorAll("*")]) {
    const tag = element.tagName.toLowerCase()
    if (tag === "style" || tag === "script") continue
    for (const name of ATTRIBUTES) {
      const value = element.getAttribute(name)
      if (value) found.push({ where: `<${tag}> ${name}`, text: value })
    }
    for (const node of element.childNodes) {
      const text = node.nodeType === Node.TEXT_NODE ? node.textContent?.trim() : ""
      if (text) found.push({ where: `<${tag}> text`, text })
    }
  }
  return found
}

/**
 * Fails when a Latin word outside the allow list is left in `container` (`allow` adds to the default
 * list). Fixture data must be Cyrillic. Content rendered in a portal is outside the render
 * container: pass `document.body` for it.
 */
export function expectNoLatin(container: HTMLElement, allow: string[] = []): void {
  const allowed = new Set([...ALLOWED, ...allow])
  const found = userText(container)
  // An empty or wrong container would otherwise pass without checking anything.
  expect(found.some(({ text }) => /\p{Script=Cyrillic}/u.test(text)), "no Russian text in the container").toBe(true)
  const leftovers = found
    .filter(({ text }) => (text.match(/\p{Script=Latin}+/gu) ?? []).some(word => !allowed.has(word)))
    .map(({ where, text }) => `${where}: ${text}`)
  expect(leftovers, "Latin text left on a Russian screen").toEqual([])
}
