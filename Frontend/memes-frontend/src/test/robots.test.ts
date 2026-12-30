import { readFileSync } from "node:fs"

// Crawlers must be able to fetch pages to see the edge's X-Robots-Tag, so the shipped file blocks nothing.
it("the shipped robots.txt allows everything", () => {
  expect(readFileSync("public/robots.txt", "utf8").trim().split(/\r?\n/)).toEqual(["User-agent: *", "Allow: /"])
})
