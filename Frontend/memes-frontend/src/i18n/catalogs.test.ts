import { en } from "./en"
import { ru } from "./ru"

type Entry = string | Record<string, string>

const names = (template: string) => new Set(Array.from(template.matchAll(/\{(\w+)\}/g), m => m[1]))
const forms = (entry: Entry) => Object.entries(typeof entry === "string" ? { text: entry } : entry)

/** The forms whose placeholders differ from the English ones. */
function mismatches(source: Entry, translated: Entry): string[] {
  const english = forms(source).map(([, template]) => names(template))
  const expected = new Set(english.flatMap(set => [...set]))
  // Only the Russian `one` form may leave the number out ("один мем"), and only when an English form does too.
  const countOptional = expected.has("count") && english.some(set => !set.has("count"))
  return forms(translated)
    .filter(([form, template]) => {
      const actual = names(template)
      if (countOptional && form === "one") actual.add("count")
      return [...actual].sort().join() !== [...expected].sort().join()
    })
    .map(([form]) => form)
}

describe("catalog placeholders", () => {
  it.each(Object.keys(en) as (keyof typeof en)[])("%s has the same placeholders in en and ru", key => {
    expect(mismatches(en[key], ru[key])).toEqual([])
  })

  it.each<[string, Entry, Entry, string[]]>([
    ["a lost placeholder", "Hi {name}", "Привет", ["text"]],
    ["a renamed placeholder", "Hi {name}", "Привет, {имя} {nom}", ["text"]],
    ["an extra placeholder", "Hi", "Привет, {name}", ["text"]],
    ["a form without the number", { one: "{count} a", other: "{count} b" }, { one: "а", few: "{count} б" }, ["one"]],
    ["the number left out as in English", { one: "one a", other: "{count} b" }, { one: "а", few: "{count} б" }, []],
    ["the number left out of another form", { one: "one a", other: "{count} b" },
      { one: "а", few: "б", many: "в", other: "г" }, ["few", "many", "other"]],
  ])("detects %s", (_, source, translated, expected) => {
    expect(mismatches(source, translated)).toEqual(expected)
  })
})
