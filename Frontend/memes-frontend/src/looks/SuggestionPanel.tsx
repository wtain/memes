import { useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import type { LookConceptSummary, LookImage, LookSuggestion } from "../types/generated/all"
import { describeLookError } from "./lookErrors"

const PAGE_SIZE = 100

type Props = {
  memesApi: MemesApi
  suggestion: LookSuggestion
  mode: "new" | "add"
  concepts: LookConceptSummary[]
  onDone: (conceptId: number) => void
  onCancel: () => void
}

/** The images of one suggested group, all ticked, with the form that turns them into a concept or another look. */
export default function SuggestionPanel({ memesApi, suggestion, mode, concepts, onDone, onCancel }: Props) {
  const [images, setImages] = useState<LookImage[] | null>(null)
  const [hasMore, setHasMore] = useState(false)
  // Ticks the owner set by hand; an untouched image is ticked unless this concept already rejected it.
  const [touched, setTouched] = useState<Record<string, boolean>>({})
  const [known, setKnown] = useState<{ conceptId: string; rejected: string[] } | null>(null)
  const [name, setName] = useState(suggestion.suggestedName ?? "")
  const [kind, setKind] = useState<"template" | "subject">("subject")
  const [conceptId, setConceptId] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    memesApi.getLookSuggestion(suggestion.id, 0, PAGE_SIZE).then(
      (page) => { if (!cancelled) { setImages(page.images); setHasMore(page.hasMore) } },
      (failure) => { if (!cancelled) setError(describeLookError(failure)) },
    )
    return () => { cancelled = true }
  }, [memesApi, suggestion.id])

  useEffect(() => {
    if (conceptId === "") return
    let cancelled = false
    memesApi.getLookConcept(Number(conceptId)).then(
      (concept) => { if (!cancelled) setKnown({ conceptId, rejected: concept.rejectedIds }) },
      (failure) => { if (!cancelled) setError(describeLookError(failure)) },
    )
    return () => { cancelled = true }
  }, [memesApi, conceptId])

  const rejected = mode === "add" && known?.conceptId === conceptId ? known.rejected : []
  const isTicked = (id: string) => touched[id] ?? !rejected.includes(id)

  async function showMore() {
    if (images === null) return
    try {
      const page = await memesApi.getLookSuggestion(suggestion.id, images.length, PAGE_SIZE)
      setImages([...images, ...page.images.filter((more) => !images.some((image) => image.id === more.id))])
      setHasMore(page.hasMore)
    } catch (failure) {
      setError(describeLookError(failure))
    }
  }

  async function submit() {
    if (images === null) return
    setBusy(true)
    setError(null)
    // Only what was shown gets a decision: unticked images are rejected, images never loaded are left alone.
    const decisions = {
      approvedIds: images.filter((image) => isTicked(image.id)).map((image) => image.id),
      rejectedIds: images.filter((image) => !isTicked(image.id)).map((image) => image.id),
    }
    try {
      const concept = mode === "new"
        ? await memesApi.createLookConcept({ kind, name, suggestionId: suggestion.id, ...decisions })
        : await memesApi.addConceptLook(Number(conceptId), { suggestionId: suggestion.id, ...decisions })
      onDone(concept.id)
    } catch (failure) {
      setError(describeLookError(failure))
      setBusy(false)
    }
  }

  const ready = images !== null && images.some((image) => isTicked(image.id))
    && (mode === "new" ? name.trim() !== "" : conceptId !== "" && known?.conceptId === conceptId)

  return (
    <div className="mt-3">
      {images === null && error === null && <p role="status">Loading images...</p>}
      <ul className="flex flex-wrap gap-2">
        {(images ?? []).map((image) => {
          const isOff = !isTicked(image.id)
          return (
            <li key={image.id}>
              <button type="button" aria-pressed={!isOff} aria-label={`${isOff ? "Include" : "Exclude"} ${image.filename}`}
                      onClick={() => setTouched({ ...touched, [image.id]: isOff })}
                      className={`block rounded ${isOff ? "opacity-30" : ""}`}>
                <img src={memesApi.getImageUrlById(image.id)} alt={image.filename} loading="lazy"
                     className="h-28 w-28 rounded object-cover" />
              </button>
              {rejected.includes(image.id) && <span className="block text-xs text-red-700">rejected earlier</span>}
            </li>
          )
        })}
      </ul>
      {hasMore && (
        <button type="button" onClick={() => void showMore()} className="mt-2 min-h-11 rounded border px-3">Show more images</button>
      )}
      <div className="mt-3 flex flex-wrap items-end gap-3">
        {mode === "new" ? (
          <>
            <label className="flex flex-col text-sm">Name
              <input value={name} onChange={(e) => setName(e.target.value)} className="min-h-11 rounded border px-2" />
            </label>
            <label className="flex flex-col text-sm">Kind
              <select value={kind} onChange={(e) => setKind(e.target.value as "template" | "subject")}
                      className="min-h-11 rounded border px-2">
                <option value="subject">subject</option>
                <option value="template">template</option>
              </select>
            </label>
          </>
        ) : (
          <label className="flex flex-col text-sm">Concept
            <select value={conceptId} onChange={(e) => setConceptId(e.target.value)} className="min-h-11 rounded border px-2">
              <option value="">Choose...</option>
              {concepts.map((concept) => (
                <option key={concept.id} value={concept.id}>{concept.name} ({concept.kind})</option>
              ))}
            </select>
          </label>
        )}
        <button type="button" disabled={!ready || busy} onClick={() => void submit()}
                className="min-h-11 rounded border px-3 disabled:opacity-50">{mode === "new" ? "Create" : "Add"}</button>
        <button type="button" onClick={onCancel} className="min-h-11 rounded border px-3">Cancel</button>
      </div>
      {error !== null && <p role="alert" className="mt-2">{error}</p>}
    </div>
  )
}
