import { ContributionRequestError } from "../api/errors"

/** Mirrors the server setting `contributions.note_max_chars` (environments/settings.yaml); the server enforces it. */
export const NOTE_MAX_CHARS = 1000
export const COMMENT_MAX_CHARS = 300

export const FLAG_REASONS: ReadonlyArray<readonly [string, string]> = [
  ["duplicate", "Duplicate of another meme"],
  ["not_a_meme", "Not a meme"],
  ["offensive", "Offensive"],
  ["broken_image", "Broken image"],
  ["other", "Other"],
]

export const GENERIC_MESSAGE = "Something went wrong."

/** Shown in a suggestion dialog when the owner already decided the caller's pending row (it stays "pending" on prod). */
export const REVIEWED_HINT = "Your last suggestion was reviewed. A new one will be reviewed separately."

export const BAD_ADDRESS_MESSAGE = "That meme address is not valid."

const MESSAGES: Record<string, string> = {
  no_change: "Nothing changed.",
  daily_cap: "Daily limit reached.",
  too_long: "That text is not acceptable.",
  bad_text: "That text is not acceptable.",
  comment_required: "Please add a short comment.",
  bad_duplicate: BAD_ADDRESS_MESSAGE,
  not_pending: "It was already settled.",
}

/** A fixed message per reason code. The server's own text (and the user's text) never reaches the page. */
export function messageFor(error: unknown): string {
  if (!(error instanceof ContributionRequestError)) return GENERIC_MESSAGE
  // Any 429 is a limit: the daily cap has a code, the per-minute rate limit a plain string.
  if (error.status === 429) return MESSAGES.daily_cap
  if (error.code !== undefined && Object.hasOwn(MESSAGES, error.code)) return MESSAGES[error.code]
  return GENERIC_MESSAGE
}
