import { useId, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import type { ContributionContext } from "../types/generated/all"
import { Button } from "../ui"
import { DialogShell } from "./DialogShell"
import { messageFor, NOTE_MAX_CHARS, REVIEWED_HINT } from "./messages"

type Props = {
  memesApi: MemesApi
  imageId: string
  context: ContributionContext
  onClose: () => void
  onSent: () => void
}

export default function SuggestNoteDialog({ memesApi, imageId, context, onClose, onSent }: Props) {
  // A row the owner already decided is settled (it stays "pending" on prod): it neither gets replaced nor prefilled.
  const open = context.pendingNote !== null && context.pendingNote.decision === null ? context.pendingNote : null
  const reviewed = context.pendingNote !== null && open === null
  const [text, setText] = useState(open?.payload.text ?? context.note ?? "")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const boxId = useId()
  const tooLong = text.length > NOTE_MAX_CHARS

  async function send() {
    setBusy(true)
    setError(null)
    try {
      await memesApi.suggestNote({ imageId, text })
      onSent()
    } catch (e) {
      setError(messageFor(e))
      setBusy(false)
    }
  }

  return (
    <DialogShell title="Suggest a note" onClose={onClose}>
      {open !== null && <p className="text-sm text-gray-700">You already suggested a note. Sending again replaces it.</p>}
      {reviewed && <p className="text-sm text-gray-700">{REVIEWED_HINT}</p>}
      <div>
        <label htmlFor={boxId} className="block text-sm font-medium">Description note</label>
        <textarea
          id={boxId}
          className="mt-1 w-full rounded border p-2"
          rows={6}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <p className={`text-xs ${tooLong ? "text-red-700" : "text-gray-500"}`}>{text.length} / {NOTE_MAX_CHARS}</p>
        {tooLong && <p className="text-xs text-red-700">Too long: at most {NOTE_MAX_CHARS} characters.</p>}
      </div>
      {error !== null && <p role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button onClick={() => void send()} disabled={busy || text.trim() === "" || tooLong}>Send suggestion</Button>
      </div>
    </DialogShell>
  )
}
