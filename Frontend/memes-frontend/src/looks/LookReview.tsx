import { Fragment, useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import type { LookCandidatePage, LookConcept, LookImage } from "../types/generated/all"
import { describeLookError } from "./lookErrors"

const PAGE_SIZE = 100

type Props = { memesApi: MemesApi; conceptId: number; lookId: number; onApplied: (concept: LookConcept) => void }
type Verdict = "approved" | "rejected"

const asText = (value: number | null) => (value === null ? "" : String(value))

/** One look: its candidates nearest first with the two threshold lines, approve and reject, and Apply. */
export default function LookReview({ memesApi, conceptId, lookId, onApplied }: Props) {
  const [page, setPage] = useState<LookCandidatePage | null>(null)
  const [items, setItems] = useState<LookImage[]>([])
  const [changes, setChanges] = useState<Record<string, Verdict>>({})
  const [sure, setSure] = useState("")
  const [possible, setPossible] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [applied, setApplied] = useState(0)

  useEffect(() => {
    let cancelled = false
    memesApi.listLookCandidates(conceptId, lookId, 0, PAGE_SIZE).then(
      (loaded) => {
        if (cancelled) return
        setPage(loaded)
        setItems(loaded.items)
        setSure(asText(loaded.sureMax))
        setPossible(asText(loaded.possibleMax))
        setChanges({})
      },
      (failure) => { if (!cancelled) setError(describeLookError(failure)) },
    )
    return () => { cancelled = true }
  }, [memesApi, conceptId, lookId, applied])

  if (page === null) {
    return error === null ? <p role="status">Loading images...</p> : <p role="alert">{error}</p>
  }

  const sureMax = sure.trim() === "" ? null : Number(sure)
  const possibleMax = Number(possible)

  function toggle(image: LookImage, verdict: Verdict) {
    setChanges((previous) => {
      const next = { ...previous }
      // Clicking the pressed choice again takes a pending change back; a saved decision is changed by the other button.
      if (next[image.id] === verdict || image.verdict === verdict) delete next[image.id]
      else next[image.id] = verdict
      return next
    })
  }

  async function showMore() {
    try {
      const more = await memesApi.listLookCandidates(conceptId, lookId, items.length, PAGE_SIZE)
      setItems([...items, ...more.items.filter((added) => !items.some((image) => image.id === added.id))])
      setPage({ ...more, items: [] })
    } catch (failure) {
      setError(describeLookError(failure))
    }
  }

  async function apply() {
    setBusy(true)
    setError(null)
    const chosen = (verdict: Verdict) => Object.keys(changes).filter((id) => changes[id] === verdict)
    try {
      const concept = await memesApi.applyLookReview(conceptId, lookId, {
        approvedIds: chosen("approved"), rejectedIds: chosen("rejected"), sureMax, possibleMax,
      })
      onApplied(concept)
      setApplied((n) => n + 1)
    } catch (failure) {
      setError(describeLookError(failure))
    } finally {
      setBusy(false)
    }
  }

  // Each line goes before the first image beyond it, or at the end.
  const lineAt = (limit: number | null) => {
    if (limit === null || Number.isNaN(limit)) return null
    const index = items.findIndex((image) => (image.distance ?? 0) > limit)
    return index < 0 ? items.length : index
  }
  const lines = [
    { at: lineAt(sureMax), label: "Sure up to here" },
    { at: lineAt(possibleMax), label: "Possible up to here" },
  ]
  const linesAt = (index: number) => lines.filter((line) => line.at === index).map((line) => (
    <li key={line.label} aria-label={line.label} className="basis-full border-t-2 border-dashed text-xs">{line.label}</li>
  ))
  const proposed = page.proposedSureMax !== null && page.proposedPossibleMax !== null

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="flex flex-col text-sm">Sure up to
          <input type="number" step="0.005" min="0" max="2" value={sure} onChange={(e) => setSure(e.target.value)}
                 className="min-h-11 w-28 rounded border px-2" />
        </label>
        <label className="flex flex-col text-sm">Possible up to
          <input type="number" step="0.005" min="0" max="2" value={possible} onChange={(e) => setPossible(e.target.value)}
                 className="min-h-11 w-28 rounded border px-2" />
        </label>
        {proposed && (
          <button type="button" className="min-h-11 rounded border px-3"
                  onClick={() => { setSure(asText(page.proposedSureMax)); setPossible(asText(page.proposedPossibleMax)) }}>
            {`Use proposed (${page.proposedSureMax}, ${page.proposedPossibleMax})`}
          </button>
        )}
        <button type="button" disabled={busy || possible.trim() === ""} onClick={() => void apply()}
                className="min-h-11 rounded border px-3 disabled:opacity-50">Apply</button>
      </div>
      {error !== null && <p role="alert" className="mb-2">{error}</p>}
      <ul aria-label="Candidates" className="flex flex-wrap gap-3">
        {items.map((image, index) => {
          const verdict = changes[image.id] ?? image.verdict
          return (
            <Fragment key={image.id}>
              {linesAt(index)}
              <li aria-label={image.filename} className="w-32">
                <img src={memesApi.getImageUrlById(image.id)} alt={image.filename} loading="lazy"
                     className={`h-28 w-32 rounded object-cover ${verdict === "rejected" ? "opacity-30" : ""}`} />
                <span className="block text-xs text-gray-600">{image.distance}</span>
                <span className="flex gap-1">
                  <button type="button" aria-pressed={verdict === "approved"} aria-label={`Approve ${image.filename}`}
                          onClick={() => toggle(image, "approved")}
                          className={`min-h-11 flex-1 rounded border ${verdict === "approved" ? "bg-green-200" : ""}`}>✓</button>
                  <button type="button" aria-pressed={verdict === "rejected"} aria-label={`Reject ${image.filename}`}
                          onClick={() => toggle(image, "rejected")}
                          className={`min-h-11 flex-1 rounded border ${verdict === "rejected" ? "bg-red-200" : ""}`}>✗</button>
                </span>
              </li>
            </Fragment>
          )
        })}
        {linesAt(items.length)}
      </ul>
      {page.hasMore && (
        <button type="button" onClick={() => void showMore()} className="mt-3 min-h-11 rounded border px-3">Show more</button>
      )}
    </div>
  )
}
