import { ContributionRequestError } from "../api/errors"
import type { Stage } from "../features/visibility"
import type { UploadResponse } from "../types/generated/all"

/**
 * Fixed texts of the upload page. The server's own words (a refusal's detail, a per-file `reason`, the echoed file name) never
 * reach the page: a file is named by the local File the user picked, a result and a refusal by one of these texts.
 */

/** Shown on prod above the drop zone: a contributor's upload is a suggestion. */
export const REVIEW_NOTICE = "Your upload goes to the owner for review."

/** `unconfirmed`: the answer named the file in neither `uploaded[]` nor `failed[]`; it stays in the list to be sent again. */
export type FileOutcome = "accepted" | "duplicate" | "invalid" | "too_large" | "unconfirmed"

export function outcomeText(outcome: FileOutcome, stage: Stage): string {
  switch (outcome) {
    case "accepted": return stage === "prod" ? "Sent for review" : "Uploaded"
    case "duplicate": return "Already on the site"
    case "too_large": return "Larger than 20 MB"
    case "invalid": return "Not a supported image"
    case "unconfirmed": return "Not confirmed, try again"
  }
}

/**
 * The start of the per-file reason `Backend/app/services/upload_validation.py` `check_files` gives a file over the size bound
 * ("File too large: more than ... bytes"). Backend/tests/test_upload_reason_prefix.py ties the two, so a wording change fails a test.
 */
export const TOO_LARGE_REASON_PREFIX = "File too large"

export const clientTooLargeText = (name: string) => `${name}: larger than 20 MB, it will not be sent.`
export const clientBadTypeText = (name: string) => `${name}: not a supported image type, it will not be sent.`
export const notSentText = (count: number) =>
  `${count} file${count === 1 ? " was" : "s were"} not sent. They are still in the list.`

export const GENERIC_UPLOAD_MESSAGE = "Upload failed. Try again later."
const TOO_LARGE = "This upload is too large. Try fewer files at a time."
const UNAVAILABLE = "Uploads are not available right now. Try again later."

/** Request-level codes of POST /api/contributions/uploads (plan D8). */
const REQUEST_MESSAGES: Record<string, string> = {
  contributions_are_made_on_prod: "Uploads for review are made on the public site.",
  too_large: TOO_LARGE,
  too_many_files: "Too many files in one upload. Try fewer files at a time.",
  daily_cap: "Daily upload limit reached. Try again tomorrow.",
  inbox_unavailable: UNAVAILABLE,
  duplicate_check_unavailable: UNAVAILABLE,
  inbox_full: "The upload inbox is full. Try again later.",
  inbox_write_failed: "The files could not be stored. Try again later.",
}

const STATUS_MESSAGES: Record<number, string> = {
  401: "Please sign in again.",
  404: "Uploads are not available for your account.",
  413: TOO_LARGE, // the edge answers a body over its bound with a bare 413 (no JSON, no code)
  429: "Too many uploads in a short time. Try again in a minute.", // the per-client rate limit: a plain-text detail, not a code
}

/** A fixed text for a refused upload request: by reason code first, then by status. */
export function requestMessageFor(error: unknown): string {
  if (!(error instanceof ContributionRequestError)) return GENERIC_UPLOAD_MESSAGE
  if (error.code !== undefined && Object.hasOwn(REQUEST_MESSAGES, error.code)) return REQUEST_MESSAGES[error.code]
  return Object.hasOwn(STATUS_MESSAGES, error.status) ? STATUS_MESSAGES[error.status] : GENERIC_UPLOAD_MESSAGE
}

export interface FileResult {
  file: File
  outcome: FileOutcome
  /** Set when the server stored the file under another extension than its name has (it was not what the name said). */
  renamed?: string
}

const KNOWN_EXTENSIONS = ["jpg", "png", "gif", "webp", "bmp", "tif"]

/** The extension in one spelling (jpeg is jpg, tiff is tif), or "" for a name without one. */
function extensionOf(name: string): string {
  const ext = /\.([a-z]+)$/i.exec(name)?.[1].toLowerCase() ?? ""
  return ext === "jpeg" ? "jpg" : ext === "tiff" ? "tif" : ext
}

/** Only an extension from the fixed list reaches the page: the rest of the server's `saved_as` never does. */
function renamedTo(fileName: string, savedAs: string): string | undefined {
  const saved = extensionOf(savedAs)
  return KNOWN_EXTENSIONS.includes(saved) && saved !== extensionOf(fileName) ? saved : undefined
}

export function renamedText(fileName: string, renamed: string): string {
  return `Saved as .${renamed}: the file was not really a .${extensionOf(fileName)}`
}

/** One result per file of a sent batch, in batch order. `index` is the position in that request's `files` parts. */
export function resultsOf(batch: readonly File[], response: UploadResponse): FileResult[] {
  const byIndex = new Map<number, FileOutcome>()
  const savedAs = new Map<number, string>()
  for (const item of response.uploaded) {
    if (item.index === undefined) continue
    byIndex.set(item.index, item.status === "duplicate" ? "duplicate" : "accepted")
    savedAs.set(item.index, item.saved_as)
  }
  // The only per-file failure the page tells apart is the size bound (reason produced by upload_validation.check_files, see
  // TOO_LARGE_REASON_PREFIX); every other reason is "not a supported image".
  for (const item of response.failed) {
    if (item.index !== undefined) byIndex.set(item.index, item.reason.startsWith(TOO_LARGE_REASON_PREFIX) ? "too_large" : "invalid")
  }
  // A file the answer does not mention is never dropped silently: it is "unconfirmed" and stays to be sent again.
  return batch.map((file, index) => ({
    file, outcome: byIndex.get(index) ?? "unconfirmed", renamed: renamedTo(file.name, savedAs.get(index) ?? file.name),
  }))
}
