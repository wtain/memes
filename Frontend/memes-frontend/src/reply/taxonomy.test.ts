import { labelFor, maxValuesFor, optionsFor } from "./taxonomy"
import { TEST_TAXONOMY } from "./fixtures"

describe("taxonomy lookups", () => {
  it("returns English labels and falls back to the key", () => {
    expect(labelFor(TEST_TAXONOMY, "emotion", "joy")).toBe("Joy")
    expect(labelFor(TEST_TAXONOMY, "emotion", "unknown")).toBe("unknown")
    expect(labelFor(null, "emotion", "joy")).toBe("joy")
  })

  it("lists picker options with definitions", () => {
    const options = optionsFor(TEST_TAXONOMY, "stance")
    expect(options.map((o) => o.key)).toEqual(["sarcasm", "congratulate"])
    expect(options[0].definition).toContain("definition")
    expect(optionsFor(null, "stance")).toEqual([])
  })

  it("uses the taxonomy's max values, or the defaults before it loads", () => {
    expect(maxValuesFor(TEST_TAXONOMY, "emotion")).toBe(3)
    expect(maxValuesFor(null, "stance")).toBe(2)
  })

  it("returns Russian labels and leaves definitions as they are", () => {
    expect(labelFor(TEST_TAXONOMY, "emotion", "joy", "ru")).toBe("Радость")
    expect(optionsFor(TEST_TAXONOMY, "stance", "ru")[0]).toEqual({ key: "sarcasm", label: "Сарказм", definition: "Sarcasm (definition)" })
  })

  it("falls back to the English label, then the key", () => {
    const partial = {
      version: 2,
      axes: [{ name: "emotion", type: "vocabulary" as const, values: [
        { key: "joy", definition: "d", labels: { en: "Joy", ru: "", es: "" } },
        { key: "awe", definition: "d", labels: { en: "", ru: "", es: "" } },
      ] }],
    }
    expect(labelFor(partial, "emotion", "joy", "ru")).toBe("Joy")
    expect(labelFor(partial, "emotion", "awe", "ru")).toBe("awe")
    expect(optionsFor(partial, "emotion", "ru").map((o) => o.label)).toEqual(["Joy", "awe"])
  })
})
