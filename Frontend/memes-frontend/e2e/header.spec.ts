import { expect, test, type Locator, type Page } from "@playwright/test"

// The header is one row on a phone, and its menus stay on the screen (#352).

const ROLES = ["anonymous", "user", "contributor", "admin"] as const
type Role = (typeof ROLES)[number]

// 767 and 768 are the two sides of the breakpoint between the menu button and the full header.
const WIDTHS = [360, 767, 768]

// Long on purpose: the name must not decide whether the header fits.
const DISPLAY_NAME = "Aleksandra Konstantinopolskaya"

async function mockApi(page: Page, role: Role) {
  const contributor = role === "contributor" || role === "admin"
  await page.route("**/api/**", route => {
    const path = new URL(route.request().url()).pathname
    if (path === "/api/auth/me") {
      return route.fulfill({ json: { user: role === "anonymous" ? null : { displayName: DISPLAY_NAME, role } } })
    }
    if (path === "/api/diagnostics/capabilities") {
      return route.fulfill({ json: {
        stage: "prod", environment: "it", role,
        features: { admin: false, concepts: true, contribute: contributor, uploads: contributor, managePeople: role === "admin", memeFromText: false },
        auth: { googleWebClientId: null, anonymousAccess: "closed", guestAccess: true },
      } })
    }
    return route.fulfill({ json: { items: [], facets: [], hasNext: false } })
  })
}

async function expectOneRow(page: Page) {
  const boxes = await page.locator("header nav > *").evaluateAll(elements =>
    elements.map(element => element.getBoundingClientRect()).filter(box => box.width > 0).map(box => ({ top: box.top, bottom: box.bottom })))
  expect(boxes.length).toBeGreaterThan(1)
  // One row: every item overlaps the first one vertically.
  for (const box of boxes) {
    expect(box.top, "an item wrapped below the first row").toBeLessThan(boxes[0].bottom)
    expect(box.bottom).toBeGreaterThan(boxes[0].top)
  }
  // A wrap inside one item (the account block) keeps the items overlapping, so the height is checked too.
  expect((await page.locator("header").boundingBox())!.height).toBeLessThan(60)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0)
}

async function expectMenusOnScreen(page: Page) {
  const buttons = page.locator("header nav button[aria-expanded]")
  const count = await buttons.count()
  expect(count).toBeGreaterThan(0)
  const viewport = page.viewportSize()!
  for (let i = 0; i < count; i++) {
    const button = buttons.nth(i)
    await button.click()
    const box = (await button.locator("xpath=following-sibling::*[1]").boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(viewport.width)
    expect(box.y + box.height).toBeLessThanOrEqual(viewport.height)
    await page.keyboard.press("Escape")
    await expect(button).toHaveAttribute("aria-expanded", "false")
  }
}

for (const lang of ["en", "ru"]) {
  for (const role of ROLES) {
    for (const width of WIDTHS) {
      test(`${lang}, ${role}, ${width}px: one row and menus on screen`, async ({ page }) => {
        // Short, like a small phone with the browser bars: a long menu has to scroll.
        await page.setViewportSize({ width, height: 480 })
        await page.addInitScript(value => localStorage.setItem("ui.language", value), lang)
        await mockApi(page, role)
        await page.goto("/")
        await expect(page.locator("header nav")).toBeVisible()
        if (role !== "anonymous") await expect(page.locator("header nav button[aria-haspopup=menu]").last()).toBeVisible()
        await expectOneRow(page)
        await expectMenusOnScreen(page)
      })
    }
  }
}

// The language switch (#356). Inside the menu button's scroll box the box clips, not only the screen.
async function openLanguageMenu(page: Page) {
  const flag = page.getByRole("group", { name: "Language" }).getByRole("button")
  await flag.click()
  const items = page.getByRole("menuitemradio")
  await expect(items).toHaveCount(2)
  return { flag, items }
}

/** Every item is what a tap at its centre hits: nothing clips or covers it. */
async function expectClickable(items: Locator) {
  const hit = await items.evaluateAll(elements => elements.map(element => {
    const box = element.getBoundingClientRect()
    return element.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))
  }))
  expect(hit).toEqual([true, true])
}

async function openSite(page: Page, width: number) {
  await page.setViewportSize({ width, height: 480 })
  await page.addInitScript(() => localStorage.setItem("ui.language", "en"))
  await mockApi(page, "admin")
  await page.goto("/")
  await expect(page.locator("header nav button[aria-expanded]").last()).toBeVisible()
}

test("360px: the language menu opens inside the menu button's box", async ({ page }) => {
  await openSite(page, 360)
  await page.getByRole("button", { name: "Menu" }).click()
  const { items } = await openLanguageMenu(page)
  const outer = (await page.locator("#main-menu").boundingBox())!
  const inner = (await page.getByRole("menu", { name: "Language" }).boundingBox())!
  expect(inner.y).toBeGreaterThanOrEqual(outer.y)
  expect(inner.y + inner.height).toBeLessThanOrEqual(outer.y + outer.height)
  await expectClickable(items)
})

test.describe("on a touch screen", () => {
  test.use({ hasTouch: true, isMobile: true })

  for (const width of [360, 768]) {
    test(`${width}px: the language switch is 44px and does not make the header taller`, async ({ page }) => {
      await openSite(page, width)
      if (width < 768) await page.getByRole("button", { name: "Menu" }).click()
      const { flag, items } = await openLanguageMenu(page)
      const size = (await flag.boundingBox())!
      expect(size.width).toBeGreaterThanOrEqual(44)
      expect(size.height).toBeGreaterThanOrEqual(44)
      for (const item of await items.all()) expect((await item.boundingBox())!.height).toBeGreaterThanOrEqual(44)
      await expectClickable(items)

      // The narrow header has no switch of its own, so only the wide one can be stretched by it.
      if (width >= 768) {
        const header = page.locator("header")
        const height = (await header.boundingBox())!.height
        await page.getByRole("group", { name: "Language" }).evaluate(group => { group.style.display = "none" })
        expect(height).toBe((await header.boundingBox())!.height)
      }
    })
  }
})
