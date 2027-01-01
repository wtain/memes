import { TooManyRequestsError } from "../api/errors"
import type { TextKey } from "../i18n/translate"

/** What to say about a failed load: a rate limit has its own message, anything else the screen's `generic` one. */
export function loadErrorKey(error: unknown, generic: TextKey): TextKey {
  return error instanceof TooManyRequestsError ? "common.tooManyRequests" : generic
}
