import { ContributionRequestError } from "../../api/errors"
import { GENERIC_MESSAGE } from "../messages"

/** One fixed message per code of `STATUS_BY_CODE` in Backend/app/api/admin_contributions.py. The server's text never reaches the page. */
const MESSAGES: Record<string, string> = {
  not_found: "That suggestion is not in the queue any more. Reload the list.",
  not_pending: "That suggestion is no longer waiting (it was withdrawn or replaced).",
  already_decided: "That suggestion was already decided.",
  image_gone: "The meme is gone, flagged or not active here, so this cannot be accepted.",
  bad_payload: "This suggestion is unreadable and can only be rejected.",
  duplicate_gone: "The other meme does not exist here.",
  apply_failed: "The change could not be applied. Nothing was saved.",
  bad_final_text: "The final text is empty or contains characters that are not allowed.",
  too_long: "The final text is too long.",
  bad_duplicate: "A duplicate address only applies to a duplicate flag.",
  bad_comment: "The comment is not acceptable (at most 300 characters).",
  bad_cursor: "The list position is not valid. Reload the list.",
}

export const REVIEW_CODES = Object.keys(MESSAGES)

export function reviewMessageFor(error: unknown): string {
  if (!(error instanceof ContributionRequestError)) return GENERIC_MESSAGE
  if (error.code !== undefined && Object.hasOwn(MESSAGES, error.code)) return MESSAGES[error.code]
  return GENERIC_MESSAGE
}
