import { useContext, useId, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { DialogShell } from "../contributions/DialogShell"
import { FeaturesContext, useFeature } from "../features/useFeature"
import { useI18n } from "../i18n/useI18n"
import { Button } from "../ui"

const NOTE_MAX_CHARS = 500

type Props = { memesApi: MemesApi; imageId: string; onHidden: () => void }

/** The takedown switch (#343), on prod only (dev keeps showing hidden memes) and only when the backend says the caller
 * may use it. */
export function HideMemeControl({ memesApi, imageId, onHidden }: Props) {
  const { stage } = useContext(FeaturesContext)
  const mayHide = useFeature("hiddenMemes")
  const { t } = useI18n()
  const [open, setOpen] = useState(false)

  if (stage !== "prod" || !mayHide) return null

  return (
    <div className="mt-4 flex justify-end">
      <Button variant="ghost" onClick={() => setOpen(true)}>{t("hide.button")}</Button>
      {open && <HideDialog memesApi={memesApi} imageId={imageId} onHidden={onHidden} onClose={() => setOpen(false)} />}
    </div>
  )
}

// Mounted only while open, so its fields reset on every opening.
function HideDialog({ memesApi, imageId, onHidden, onClose }: Props & { onClose: () => void }) {
  const { t } = useI18n()
  const [note, setNote] = useState("")
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const noteId = useId()

  async function hide() {
    setBusy(true)
    setFailed(false)
    try {
      await memesApi.hideMeme(imageId, note.trim() || null)
      onHidden()
    } catch {
      setFailed(true)
      setBusy(false)
    }
  }

  return (
    <DialogShell title={t("hide.title")} onClose={onClose}>
      <p className="text-sm text-gray-700">{t("hide.explain")}</p>
      <div>
        <label htmlFor={noteId} className="block text-sm font-medium">{t("hide.note")}</label>
        <textarea id={noteId} className="mt-1 w-full rounded border p-2" rows={3} maxLength={NOTE_MAX_CHARS} value={note}
          onChange={e => setNote(e.target.value)} />
      </div>
      {failed && <p role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{t("hide.failed")}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>{t("hide.cancel")}</Button>
        <Button onClick={() => void hide()} disabled={busy}>{t("hide.confirm")}</Button>
      </div>
    </DialogShell>
  )
}
