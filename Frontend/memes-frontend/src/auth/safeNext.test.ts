import { describe, expect, it } from "vitest"
import { safeNext } from "./safeNext"

describe("safeNext", () => {
  it.each([
    "//evil.example", "/\\evil.example", "https://evil.example", "javascript:alert(1)", "/" + "a".repeat(600),
    "", null, undefined, "memes/abc", "/a\nb", "/a\\b",
  ])("sends %s to /", value => {
    expect(safeNext(value as string | null | undefined)).toBe("/")
  })

  it("keeps a normal relative path", () => {
    expect(safeNext("/memes/abc?x=1")).toBe("/memes/abc?x=1")
  })
})
