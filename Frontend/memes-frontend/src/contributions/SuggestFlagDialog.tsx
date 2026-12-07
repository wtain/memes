import { useId, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import type { Contribution, ContributionFlagRequest } from "../types/generated/all"
import { Button } from "../ui"
import { DialogShell } from "./DialogShell"
import { BAD_ADDRESS_MESSAGE, COMMENT_MAX_CHARS, FLAG_REASONS, messageFor, REVIEWED_HINT } from "./messages"
import { parseMemeId } from "./parseMemeId"

type Props = {
  memesApi: MemesApi
  imageId: string
  pendingFlag: Contribution | null
  onClose: () => void
  onSent: () => void
}

export default function SuggestFlagDialog({ memesApi, imageId, pendingFlag: row, onClose, onSent }: Props) {
  // A row the owner already decided is settled (it stays "pending" on prod): it neither gets replaced nor prefilled.
  const pendingFlag = row !== null && row.decision === null ? row : null
  const reviewed = row !== null && pendingFlag === null
  const [reason, setReason] = useState<string>(pendingFlag?.payload.reason ?? "")
  const [comment, setComment] = useState(pendingFlag?.payload.comment ?? "")
  const [other, setOther] = useState(pendingFlag?.payload.duplicateOf ?? "")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const commentId = useId()
  const otherId = useId()
  const trimmed = comment.trim()

  const missingComment = reason === "other" && trimmed === ""
  const missingOther = reason === "duplicate" && other.trim() === ""
  const canSend = reason !== "" && !missingComment && !missingOther && comment.length <= COMMENT_MAX_CHARS && !busy

  async function send() {
    const request: ContributionFlagRequest = { imageId, reason }
    if (trimmed !== "") request.comment = trimmed
    if (reason === "duplicate") {
      const id = parseMemeId(other)
      if (id === null) {
        setError(BAD_ADDRESS_MESSAGE)
        return
      }
      request.duplicateOf = id
    }
    setBusy(true)
    setError(null)
    try {
      await memesApi.suggestFlag(request)
      onSent()
    } catch (e) {
      setError(messageFor(e))
      setBusy(false)
    }
  }

  return (
    <DialogShell title="Suggest a flag" onClose={onClose}>
      {pendingFlag !== null && (
        <p className="text-sm text-gray-700">You already suggested a flag. Sending again replaces it.</p>
      )}
      {reviewed && <p className="text-sm text-gray-700">{REVIEWED_HINT}</p>}
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Reason</legend>
        {FLAG_REASONS.map(([value, label]) => (
          <label key={value} className="flex items-center gap-2">
            <input type="radio" name="flag-reason" value={value} checked={reason === value} onChange={() => setReason(value)} />
            {label}
          </label>
        ))}
      </fieldset>
      {reason === "duplicate" && (
        <div>
          <label htmlFor={otherId} className="block text-sm font-medium">Other meme (page address or id)</label>
          <input id={otherId} className="mt-1 w-full rounded border p-2" value={other} onChange={(e) => setOther(e.target.value)} />
        </div>
      )}
      <div>
        <label htmlFor={commentId} className="block text-sm font-medium">Comment</label>
        <textarea id={commentId} className="mt-1 w-full rounded border p-2" rows={3} value={comment} onChange={(e) => setComment(e.target.value)} />
        <p className={`text-xs ${comment.length > COMMENT_MAX_CHARS ? "text-red-700" : "text-gray-500"}`}>
          {comment.length} / {COMMENT_MAX_CHARS}
        </p>
      </div>
      {error !== null && <p role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button onClick={() => void send()} disabled={!canSend}>Send suggestion</Button>
      </div>
    </DialogShell>
  )
}
