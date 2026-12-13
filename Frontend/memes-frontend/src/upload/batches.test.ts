import { readFileSync } from "node:fs"
import { resolve } from "node:path"
import {
  CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES, CONTRIBUTIONS_UPLOAD_MAX_FILES, MAX_FILE_SIZE, limitsFor, planBatches,
} from "./batches"

/** A scalar of the top-level `contributions:` block of environments/settings.prod.yaml (no YAML library in the web app). */
function prodContributionsSetting(key: string): number {
  const yaml = readFileSync(resolve(process.cwd(), "../../environments/settings.prod.yaml"), "utf8")
  const block = yaml.split(/\r?\n(?=\S)/).find(part => /^contributions:\s*(#.*)?(\r?\n|$)/.test(part))
  expect(block, "settings.prod.yaml has a contributions block").toBeDefined()
  const match = new RegExp(`^\\s+${key}:\\s*([0-9.]+)`, "m").exec(block!)
  expect(match, `contributions.${key} in settings.prod.yaml`).not.toBeNull()
  return Number(match![1])
}

describe("the prod bounds mirror environments/settings.prod.yaml", () => {
  it("CONTRIBUTIONS_UPLOAD_MAX_FILES is contributions.upload_max_files", () => {
    expect(CONTRIBUTIONS_UPLOAD_MAX_FILES).toBe(prodContributionsSetting("upload_max_files"))
  })

  it("CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES is contributions.upload_max_body_mb x 1024 x 1024", () => {
    expect(CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES).toBe(prodContributionsSetting("upload_max_body_mb") * 1024 * 1024)
  })
})

describe("planBatches", () => {
  const file = (name: string, size: number) => {
    const f = new File(["x"], name)
    Object.defineProperty(f, "size", { value: size })
    return f
  }

  it("puts a file of the largest allowed size alone in a request under the prod body bound", () => {
    const files = [file("a", MAX_FILE_SIZE), file("b", MAX_FILE_SIZE), file("c", MAX_FILE_SIZE)]
    const batches = planBatches(files, limitsFor("prod"))
    expect(batches.map(b => b.length)).toEqual([2, 1])
  })

  it("is one request on dev for up to 50 files", () => {
    const files = Array.from({ length: 50 }, (_, i) => file(`m${i}`, MAX_FILE_SIZE))
    expect(planBatches(files, limitsFor("dev"))).toHaveLength(1)
  })
})
