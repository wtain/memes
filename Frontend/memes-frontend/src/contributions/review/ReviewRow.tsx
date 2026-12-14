import { useId, useState } from "react"
import { Link } from "react-router-dom"
import type { MemesApi } from "../../api/MemesApi"
import type { ContributionDecideRequest, ContributionReviewItem } from "../../types/generated/all"
import { Button } from "../../ui"
import { BAD_ADDRESS_MESSAGE, COMMENT_MAX_CHARS, FLAG_REASONS, uploadSizeText } from "../messages"
import { parseMemeId } from "../parseMemeId"
import { reviewMessageFor } from "./messages"
import NoteDiff from "./NoteDiff"

type Props = { memesApi: MemesApi; item: ContributionReviewItem; onDecided: (item: ContributionReviewItem) => void }

const REASON_LABELS: Record<string, string> = Object.fromEntries(FLAG_REASONS)
const KIND_LABELS: Record<ContributionReviewItem["kind"], string> = { note: "Note", flag: "Flag", upload: "Upload" }

function stateText(item: ContributionReviewItem): string {
  if (item.decision?.result === "accepted") return "Accepted"
  if (item.decision?.result === "rejected") return "Rejected"
  if (item.status === "withdrawn") return "Withdrawn"
  if (item.status === "superseded") return "Replaced by a newer suggestion"
  return "Waiting"
}

function contributorLabel(item: ContributionReviewItem): string {
  return `${item.contributorName ?? "Unknown contributor"}${item.contributorDisabled ? " (disabled)" : ""}`
}

/** One pulled suggestion. Every text here was written by someone else: it is rendered as React text, never as markup. An upload (A6)
 * has no image here: its file reaches the ingestion inbox with a pull (rows and files arrive at different times), and its bytes are
 * never previewed. Accept and reject only record the decision. */
export default function ReviewRow({ memesApi, item, onDecided }: Props) {
  const proposal = item.kind === "note" ? (item.payload?.text ?? "") : ""
  const [finalText, setFinalText] = useState(proposal)
  const [comment, setComment] = useState("")
  const [keeper, setKeeper] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const finalId = useId()
  const commentId = useId()
  const keeperId = useId()

  const open = item.status === "pending" && item.decision === null
  const unreadable = item.payloadProblem !== null || item.payload === null
  // The suggested keeper is text from prod: only a real meme id becomes a link.
  const duplicateId = item.payload?.duplicateOf === undefined ? null : parseMemeId(item.payload.duplicateOf)
  const isDuplicate = item.kind === "flag" && item.payload?.reason === "duplicate"

  async function decide(decision: "accepted" | "rejected") {
    const request: ContributionDecideRequest = { decision }
    const trimmed = comment.trim()
    if (trimmed !== "") request.comment = trimmed
    if (decision === "accepted" && !unreadable) {
      if (item.kind === "note" && finalText !== proposal) request.finalText = finalText
      if (isDuplicate && keeper.trim() !== "") {
        const id = parseMemeId(keeper)
        if (id === null) {
          setError(BAD_ADDRESS_MESSAGE)
          return
        }
        if (id !== duplicateId) request.duplicateOf = id
      }
    }
    setBusy(true)
    setError(null)
    try {
      onDecided(await memesApi.decideContribution(item.id, request))
    } catch (e) {
      setError(reviewMessageFor(e))
      setBusy(false)
    }
  }

  return (
    <li className={`flex gap-3 rounded border p-3 ${open ? "bg-white" : "bg-gray-100 text-gray-600"}`}>
      {item.imageId !== null && (
        <Link to={`/memes/${encodeURIComponent(item.imageId)}`} className="shrink-0" aria-label="Open meme">
          <img src={memesApi.getImageUrlById(item.imageId)} alt="" loading="lazy" className="h-24 w-24 rounded object-cover" />
        </Link>
      )}
      <div className="min-w-0 flex-1 space-y-2">
        <p className="text-xs uppercase text-gray-500">
          {KIND_LABELS[item.kind]} from <strong className="normal-case">{contributorLabel(item)}</strong>
        </p>

        {item.payload !== null && item.payloadProblem === "hash_mismatch" && (
          <p className="text-sm text-red-800">This suggestion does not match its stored hash. It can only be rejected.</p>
        )}
        {item.payload === null ? (
          <p className="text-sm">Unreadable suggestion.</p>
        ) : item.kind === "note" ? (
          <div className="space-y-1">
            <p className="text-xs uppercase text-gray-500">Current note</p>
            <p className="whitespace-pre-wrap break-words text-sm">{item.currentNote ?? "(none)"}</p>
            <p className="text-xs uppercase text-gray-500">Suggested note</p>
            <p className="whitespace-pre-wrap break-words text-sm">{proposal}</p>
            <NoteDiff before={item.currentNote ?? ""} after={proposal} />
          </div>
        ) : item.kind === "upload" ? (
          <div className="space-y-1">
            <p className="break-words text-sm">
              {`Uploaded file: ${item.payload.fileName ?? ""}, ${uploadSizeText(item.payload.size)}. The file comes to the ingestion inbox with a pull; it is ingested like any other file.`}
            </p>
            <p className="break-all font-mono text-xs text-gray-600">{`sha256 ${item.payload.sha256 ?? ""}`}</p>
          </div>
        ) : (
          <div className="space-y-1">
            <p className="text-sm">
              Flag: {Object.hasOwn(REASON_LABELS, item.payload?.reason ?? "") ? REASON_LABELS[item.payload?.reason ?? ""] : item.payload?.reason}
            </p>
            {item.payload?.comment !== undefined && <p className="whitespace-pre-wrap break-words text-sm">{item.payload.comment}</p>}
            {item.payload?.duplicateOf !== undefined && (
              <p className="text-sm">
                Other meme:{" "}
                {duplicateId !== null
                  ? <Link className="text-blue-600 underline" to={`/memes/${encodeURIComponent(duplicateId)}`}>{duplicateId}</Link>
                  : <span>{BAD_ADDRESS_MESSAGE}</span>}
              </p>
            )}
            {item.currentlyFlagged && <p className="text-xs text-gray-600">This meme is already flagged here.</p>}
          </div>
        )}

        {item.earlierDecision !== null && (
          <p className="text-xs text-gray-600">
            An earlier suggestion of this person for this meme was {item.earlierDecision.result === "accepted" ? "accepted" : "rejected"}.
          </p>
        )}

        <p className="text-sm font-medium">{stateText(item)}</p>
        {item.decision?.comment != null && item.decision.comment !== "" && (
          <p className="whitespace-pre-wrap break-words text-sm">{item.decision.comment}</p>
        )}
        {item.alreadyFlagged && <p className="text-sm">The meme was already flagged, so its flag was left as it was.</p>}

        {open && (
          <div className="space-y-2">
            {item.kind === "note" && !unreadable && (
              <div>
                <label htmlFor={finalId} className="block text-sm font-medium">Final text</label>
                <textarea id={finalId} className="mt-1 w-full rounded border p-2" rows={4} value={finalText} onChange={(e) => setFinalText(e.target.value)} />
              </div>
            )}
            {isDuplicate && !unreadable && (
              <div>
                <label htmlFor={keeperId} className="block text-sm font-medium">Keeper meme (page address or id)</label>
                <input id={keeperId} className="mt-1 w-full rounded border p-2" placeholder="Leave empty to keep the suggested one" value={keeper} onChange={(e) => setKeeper(e.target.value)} />
              </div>
            )}
            <div>
              <label htmlFor={commentId} className="block text-sm font-medium">Comment</label>
              <textarea id={commentId} className="mt-1 w-full rounded border p-2" rows={2} maxLength={COMMENT_MAX_CHARS} value={comment} onChange={(e) => setComment(e.target.value)} />
            </div>
            {error !== null && <p role="alert" className="rounded border border-red-300 bg-red-50 p-2 text-red-800">{error}</p>}
            <div className="flex gap-2">
              <Button onClick={() => void decide("accepted")} disabled={busy || unreadable}>Accept</Button>
              <Button variant="ghost" onClick={() => void decide("rejected")} disabled={busy}>Reject</Button>
            </div>
          </div>
        )}
      </div>
    </li>
  )
}
