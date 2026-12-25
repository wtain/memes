import { translate, type TextKey, type TextParams } from "../i18n/translate"
import { sourceLabel } from "./popularitySources"

const en = (key: TextKey, params?: TextParams) => translate("en", key, params)
const ru = (key: TextKey, params?: TextParams) => translate("ru", key, params)

describe("sourceLabel", () => {
  it("maps a known source to its label", () => {
    expect(sourceLabel("hash_in_batch", en)).toBe("Identical files dropped together")
  })

  it("labels the manual adjustment source", () => {
    expect(sourceLabel("adjustment", en)).toBe("Manual adjustment")
  })

  it("labels the comics build source", () => {
    expect(sourceLabel("comics_build", en)).toBe("Comics built")
  })

  it("falls back to the raw key for an unknown source", () => {
    expect(sourceLabel("manual", en)).toBe("manual")
  })

  it.each(["constructor", "toString", "__proto__"])("does not read %s from the prototype", key => {
    expect(sourceLabel(key, en)).toBe(key)
  })

  it("follows the language", () => {
    expect(sourceLabel("adjustment", ru)).toBe("Ручная корректировка")
  })
})
