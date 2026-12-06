const MAX_LENGTH = 512

/**
 * The value when it is a single-slash relative path within limits, else "/". Rejects protocol-relative
 * ("//x"), backslashes ("/\x"), absolute URLs, schemes and control characters (open redirect guard).
 */
export function safeNext(value: string | null | undefined): string {
  if (typeof value !== "string" || value.length === 0 || value.length > MAX_LENGTH) return "/"
  if (value[0] !== "/" || value[1] === "/") return "/"
  // eslint-disable-next-line no-control-regex
  if (/[\\\u0000-\u001f\u007f]/.test(value)) return "/"
  return value
}
