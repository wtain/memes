/** A read was refused by a rate limit (HTTP 429). */
export class TooManyRequestsError extends Error {
  constructor(message = "Too many requests: 429") {
    super(message)
    this.name = "TooManyRequestsError"
  }
}

/** There is no such meme: an unknown id (404) or one that is not an id (422). */
export class MemeNotFoundError extends Error {
  constructor() {
    super("Meme not found")
    this.name = "MemeNotFoundError"
  }
}

/** The server rejected the request (HTTP 422). `details` holds the server's messages only (never the input). */
export class MessageSearchValidationError extends Error {
  readonly details: string[]
  constructor(details: string[]) {
    super("The message search request was rejected")
    this.name = "MessageSearchValidationError"
    this.details = details
  }
}

/** Any other failure of the message search. The message is fixed text: it never contains the user's message. */
export class MessageSearchFailedError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`Message search failed (HTTP ${status})`)
    this.name = "MessageSearchFailedError"
    this.status = status
  }
}

/** A rating call failed. The message is fixed text: it never contains the user's message. */
export class RatingFailedError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`Rating request failed (HTTP ${status})`)
    this.name = "RatingFailedError"
    this.status = status
  }
}

/** A curator request call failed. The message is fixed text: it never contains the user's input. */
export class CuratorRequestError extends Error {
  readonly status: number
  /** The server's reason code when it sent one (a string `detail`, e.g. a recut 409). */
  readonly code?: string
  constructor(status: number, code?: string) {
    super(`Curator request failed (HTTP ${status})`)
    this.name = "CuratorRequestError"
    this.status = status
    this.code = code
  }
}

/** A comics request failed. `detail` is the server's `detail` object (empty when the body has none, is not JSON or is a string). */
export class ComicsRequestError extends Error {
  readonly status: number
  readonly code?: string
  readonly detail: Record<string, unknown>
  constructor(status: number, detail: Record<string, unknown> = {}) {
    super(`Comics request failed (HTTP ${status})`)
    this.name = "ComicsRequestError"
    this.status = status
    this.detail = detail
    this.code = typeof detail.code === "string" ? detail.code : undefined
  }
}

/** A concept-looks call failed. `code` is the server's reason code (`detail.code`). */
export class LookConceptRequestError extends Error {
  readonly status: number
  readonly code?: string
  constructor(status: number, code?: string) {
    super(`Concept request failed (HTTP ${status})`)
    this.name = "LookConceptRequestError"
    this.status = status
    this.code = code
  }
}

/** A people-management call failed. `code` is the server's reason code (a string `detail`); the message is fixed text and never carries an email. */
export class PeopleRequestError extends Error {
  readonly status: number
  readonly code?: string
  constructor(status: number, code?: string) {
    super(`People request failed (HTTP ${status})`)
    this.name = "PeopleRequestError"
    this.status = status
    this.code = code
  }
}

/** A takedown call failed. The message is fixed text: it never contains the note. */
export class HiddenRequestError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`Hidden memes request failed (HTTP ${status})`)
    this.name = "HiddenRequestError"
    this.status = status
  }
}

/** A contributions call failed. `code` is the server's reason code (a string `detail`); the message is fixed text and never carries a note or comment. */
export class ContributionRequestError extends Error {
  readonly status: number
  readonly code?: string
  constructor(status: number, code?: string) {
    super(`Contribution request failed (HTTP ${status})`)
    this.name = "ContributionRequestError"
    this.status = status
    this.code = code
  }
}

export function isAbortError(error: unknown): boolean {
  if (error instanceof DOMException && error.name === "AbortError") return true
  if (error && typeof error === "object") {
    const e = error as Record<string, unknown>
    return e.name === "AbortError"
  }
  return false
}
