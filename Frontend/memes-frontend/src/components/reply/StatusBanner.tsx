import type { ErrorKind, Status } from "../../reply/messageSearchReducer"
import { useI18n } from "../../i18n/useI18n"
import type { TextKey } from "../../i18n/translate"

type Props = {
  status: Status
  fallback: string
  error: ErrorKind | null
  onRetry: () => void
}

const REASONS: Record<string, TextKey> = {
  unavailable: "reply.reason.unavailable",
  timeout: "reply.reason.timeout",
  invalid_output: "reply.reason.invalid_output",
  breaker_open: "reply.reason.breaker_open",
  embed_unavailable: "reply.reason.embed_unavailable",
  empty_input: "reply.reason.empty_input",
}

function reasonKeys(fallback: string): TextKey[] {
  return fallback.split("+").flatMap((part) => (Object.hasOwn(REASONS, part) ? [REASONS[part]] : []))
}

function InfoMessage({ status, fallback }: Pick<Props, "status" | "fallback">) {
  const { t } = useI18n()
  if (status === "reading") {
    return <p className="rounded-md bg-blue-50 p-3">{t("reply.status.reading")}</p>
  }
  if (status === "degraded") {
    const reasons = reasonKeys(fallback).map((key) => t(key)).join("; ")
    return (
      <div className="rounded-md bg-yellow-50 p-3">
        <strong>{t("reply.degraded.title")}</strong> {reasons ? t("reply.degraded.textWithReasons", { reasons }) : t("reply.degraded.text")}
      </div>
    )
  }
  if (status === "unavailable") {
    return <p className="rounded-md bg-gray-100 p-3">{t("reply.status.unavailable")}</p>
  }
  return null
}

/**
 * The informational messages live in ONE polite live region that is always mounted (a region that mounts together
 * with its text is announced unreliably); the error keeps role="alert".
 */
export default function StatusBanner({ status, fallback, error, onRetry }: Props) {
  return (
    <>
      <div role="status" aria-live="polite" className="empty:sr-only">
        <InfoMessage status={status} fallback={fallback} />
      </div>
      {status === "error" && <ErrorAlert error={error} onRetry={onRetry} />}
    </>
  )
}

function ErrorAlert({ error, onRetry }: Pick<Props, "error" | "onRetry">) {
  const { t } = useI18n()
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md bg-red-50 p-3">
      <span>
        {t(error === "validation" ? "reply.error.validation" : "reply.error.failed")}
      </span>
      <button type="button" onClick={onRetry} className="min-h-11 rounded border px-3">{t("common.tryAgain")}</button>
    </div>
  )
}
