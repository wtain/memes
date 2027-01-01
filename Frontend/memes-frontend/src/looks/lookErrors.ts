import { LookConceptRequestError } from "../api/errors"

const MESSAGES: Record<string, string> = {
  name_taken: "A concept of this kind already has that name.",
  invalid_name: "A name needs 1 to 80 characters and cannot contain a comma or a colon.",
  no_approved_images: "Keep at least one image ticked.",
  suggestion_used: "That group has already been used.",
  invalid_thresholds: "The sure threshold cannot be above the possible one, and both must be between 0 and 2.",
  conflicting_decisions: "An image cannot be both approved and rejected.",
  not_found: "That is no longer there.",
}

export function describeLookError(error: unknown): string {
  const code = error instanceof LookConceptRequestError ? error.code : undefined
  return (code !== undefined && MESSAGES[code]) || "The request failed. Try again."
}
