import type { Stage } from "../features/visibility"

/** One file's bound on both routes (the server refuses a larger file per file). */
export const MAX_FILE_SIZE = 20 * 1024 * 1024
/** How many files the page holds at once. */
export const MAX_SELECTED_FILES = 50

/**
 * The capabilities answer does not carry the upload bounds, so these mirror the server settings by name:
 * - contributions.upload_max_files (environments/settings.prod.yaml: 10; more files in one request: 422 too_many_files);
 * - contributions.upload_max_body_mb (settings.prod.yaml: 45, in MiB: the backend multiplies by 1024 x 1024, and the edge's
 *   request_body bound of /api/contributions/uploads equals it; a larger body: 413).
 * Dev's POST /api/uploads takes up to 50 files (upload_validation.MAX_FILES) and has no body bound.
 */
export const CONTRIBUTIONS_UPLOAD_MAX_FILES = 10
export const CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES = 45 * 1024 * 1024
const DEV_UPLOAD_MAX_FILES = 50

/** Room kept for the multipart framing: per request, and per file part (boundary, headers, the file name up to 4 bytes a character). */
const REQUEST_OVERHEAD_BYTES = 1024
const PART_OVERHEAD_BYTES = 512

export interface BatchLimits {
  maxFiles: number
  maxBodyBytes: number
}

export function limitsFor(stage: Stage): BatchLimits {
  return stage === "prod"
    ? { maxFiles: CONTRIBUTIONS_UPLOAD_MAX_FILES, maxBodyBytes: CONTRIBUTIONS_UPLOAD_MAX_BODY_BYTES }
    : { maxFiles: DEV_UPLOAD_MAX_FILES, maxBodyBytes: Number.POSITIVE_INFINITY }
}

function partBytes(file: File): number {
  return file.size + PART_OVERHEAD_BYTES + 4 * file.name.length
}

/**
 * Splits the files, in order, into requests of at most `maxFiles` files whose estimated body stays within `maxBodyBytes`.
 * A file is at most MAX_FILE_SIZE (the page never sends a larger one), so each file fits a request on its own.
 */
export function planBatches(files: readonly File[], limits: BatchLimits): File[][] {
  const batches: File[][] = []
  let current: File[] = []
  let bytes = REQUEST_OVERHEAD_BYTES
  for (const file of files) {
    const size = partBytes(file)
    if (current.length > 0 && (current.length >= limits.maxFiles || bytes + size > limits.maxBodyBytes)) {
      batches.push(current)
      current = []
      bytes = REQUEST_OVERHEAD_BYTES
    }
    current.push(file)
    bytes += size
  }
  if (current.length > 0) batches.push(current)
  return batches
}
