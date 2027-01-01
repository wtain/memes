import { useContext } from "react"
import { Link } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { FLAG_REASONS, uploadSizeText } from "../contributions/messages"
import { useContributions } from "../contributions/useContributions"
import { FeaturesContext } from "../features/useFeature"
import type { Contribution } from "../types/generated/all"
import { Button } from "../ui"

type Props = { memesApi: MemesApi }

const REASON_LABELS: Record<string, string> = Object.fromEntries(FLAG_REASONS)
const KIND_LABELS: Record<Contribution["kind"], string> = { note: "Note", flag: "Flag", upload: "Upload" }

function stateLabel(item: Contribution): string {
  if (item.decision?.result === "accepted") return "Accepted"
  if (item.decision?.result === "rejected") return "Not accepted"
  if (item.status === "withdrawn") return "Withdrawn"
  if (item.status === "superseded") return "Replaced by a newer suggestion"
  return "Waiting"
}

/** What was proposed, as plain text (React escapes it; nothing here is HTML). */
function Proposal({ item }: { item: Contribution }) {
  if (item.kind === "note") return <p className="whitespace-pre-wrap break-words">{item.payload.text}</p>
  if (item.kind === "upload") {
    return (
      <div className="space-y-1">
        <p className="break-words">{item.payload.fileName}</p>
        <p className="text-sm text-gray-700">{uploadSizeText(item.payload.size)}</p>
      </div>
    )
  }
  const reason = item.payload.reason
  return (
    <div className="space-y-1">
      <p>Flag: {Object.hasOwn(REASON_LABELS, reason) ? REASON_LABELS[reason] : reason}</p>
      {item.payload.comment !== undefined && <p className="whitespace-pre-wrap break-words text-sm text-gray-700">{item.payload.comment}</p>}
      {item.payload.duplicateOf !== undefined && (
        <p className="text-sm">
          Other meme: <Link className="text-blue-600 underline" to={`/memes/${encodeURIComponent(item.payload.duplicateOf)}`}>{item.payload.duplicateOf}</Link>
        </p>
      )}
    </div>
  )
}

export default function MySuggestionsPage({ memesApi }: Props) {
  const { stage } = useContext(FeaturesContext)
  const onProd = stage === "prod"
  const list = useContributions(memesApi, onProd)

  if (!onProd) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold">My suggestions</h1>
        <p className="text-sm text-gray-700">Suggestions are made on the prod site</p>
      </div>
    )
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">My suggestions</h1>
      {list.error !== null && (
        <p role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-red-800">{list.error}</p>
      )}
      {list.loading && <p className="text-sm text-gray-500">Loading...</p>}
      {!list.loading && !list.failed && list.items.length === 0 && (
        <p className="text-sm text-gray-700">You have no suggestions yet.</p>
      )}
      <ul className="space-y-3">
        {list.items.map((item) => (
          <li key={item.id} className="flex gap-3 rounded border bg-white p-3">
            {/* no picture link: an upload has no meme yet, and a meme hidden on prod has no picture (#343) */}
            {item.imageId !== null && item.imageUrl !== null && (
              <Link to={`/memes/${encodeURIComponent(item.imageId)}`} className="shrink-0">
                <img src={memesApi.getImageUrlById(item.imageId)} alt="" loading="lazy" className="h-20 w-20 rounded object-cover" />
              </Link>
            )}
            <div className="min-w-0 flex-1 space-y-1">
              <p className="text-xs uppercase text-gray-500">{KIND_LABELS[item.kind]}</p>
              <Proposal item={item} />
              <p className="text-sm font-medium">{stateLabel(item)}</p>
              {item.decision?.comment != null && item.decision.comment !== "" && (
                <div className="text-sm text-gray-700">
                  <p className="text-xs uppercase text-gray-500">Comment from the reviewer:</p>
                  <p className="whitespace-pre-wrap break-words">{item.decision.comment}</p>
                </div>
              )}
              {item.decision?.result === "accepted" && item.kind === "flag" && (
                <p className="text-sm text-gray-700">The meme will leave the site with a later update.</p>
              )}
              {/* an upload cannot be withdrawn: the file reaches the library inbox with the next pull whatever the row says (A6 D4) */}
              {item.status === "pending" && item.decision === null && item.kind !== "upload" && (
                <div className="flex items-center gap-2">
                  <Button variant="ghost" onClick={() => void list.withdraw(item.id)} disabled={list.busy}>Withdraw</Button>
                  <span className="text-xs text-gray-500">It may already be under review.</span>
                </div>
              )}
            </div>
          </li>
        ))}
      </ul>
      {list.hasMore && <Button onClick={() => void list.showMore()} disabled={list.busy}>Show more</Button>}
    </div>
  )
}
