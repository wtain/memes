import { useEffect, useRef, useState } from "react"
import { useI18n } from "../../i18n/useI18n"

type Props = {
  onConfirm: () => Promise<boolean>
}

type Phase = "idle" | "confirming" | "working" | "done" | "failed"

export default function ForgetTextButton({ onConfirm }: Props) {
  const { t } = useI18n()
  const [phase, setPhase] = useState<Phase>("idle")
  const forgetRef = useRef<HTMLButtonElement>(null)
  const refocus = useRef(false)

  // After the confirm step closes, focus returns to the button that opened it.
  useEffect(() => {
    if (phase === "confirming" || phase === "working") return
    if (!refocus.current) return
    refocus.current = false
    forgetRef.current?.focus()
  }, [phase])

  async function confirm() {
    setPhase("working")
    const ok = await onConfirm()
    refocus.current = true
    setPhase(ok ? "done" : "failed")
  }

  function cancel() {
    refocus.current = true
    setPhase("idle")
  }

  const confirming = phase === "confirming" || phase === "working"

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      {confirming ? (
        <>
          <span>{t("reply.forget.warning")}</span>
          <button type="button" disabled={phase === "working"} onClick={confirm} className="min-h-11 rounded border px-3">{t("reply.forget.confirm")}</button>
          <button type="button" disabled={phase === "working"} onClick={cancel} className="min-h-11 rounded border px-3">{t("reply.forget.cancel")}</button>
        </>
      ) : (
        <button ref={forgetRef} type="button" onClick={() => setPhase("confirming")} className="min-h-11 text-blue-600 hover:underline">
          {t("reply.forget.button")}
        </button>
      )}
      <span role="status" className="sr-only">{phase === "done" ? t("reply.forget.done") : ""}</span>
      {phase === "done" && <span aria-hidden="true">{t("reply.forget.done")}</span>}
      {phase === "failed" && <span role="alert" className="text-red-700">{t("reply.forget.failed")}</span>}
    </div>
  )
}
