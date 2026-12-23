import { useEffect, useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import { LookConceptRequestError } from "../api/errors"
import type { MemesApi } from "../api/MemesApi"
import { describeLookError } from "../looks/lookErrors"
import SuggestionPanel from "../looks/SuggestionPanel"
import type { LookConceptSummary, LookSuggestion } from "../types/generated/all"

type Props = { memesApi: MemesApi }

const PAGE_SIZE = 20

export default function LookConceptsPage({ memesApi }: Props) {
  const navigate = useNavigate()
  const [concepts, setConcepts] = useState<LookConceptSummary[]>([])
  const [suggestions, setSuggestions] = useState<LookSuggestion[] | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [open, setOpen] = useState<{ id: number; mode: "new" | "add" } | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([memesApi.listLookConcepts(), memesApi.listLookSuggestions(0, PAGE_SIZE)]).then(
      ([list, page]) => {
        if (cancelled) return
        setConcepts(list.items)
        setSuggestions(page.items)
        setHasMore(page.hasMore)
      },
      (failure) => {
        if (cancelled) return
        // The list routes answer 404 only where concepts.looks.enabled is off.
        setError(failure instanceof LookConceptRequestError && failure.status === 404
          ? "Concept looks are not enabled for this environment." : describeLookError(failure))
      },
    )
    return () => { cancelled = true }
  }, [memesApi])

  async function showMore() {
    if (suggestions === null) return
    try {
      const page = await memesApi.listLookSuggestions(suggestions.length, PAGE_SIZE)
      setSuggestions([...suggestions, ...page.items.filter((more) => !suggestions.some((s) => s.id === more.id))])
      setHasMore(page.hasMore)
    } catch (failure) {
      setError(describeLookError(failure))
    }
  }

  async function dismiss(id: number) {
    setError(null)
    try {
      await memesApi.dismissLookSuggestion(id)
      setSuggestions((previous) => previous?.filter((s) => s.id !== id) ?? null)
    } catch (failure) {
      setError(describeLookError(failure))
    }
  }

  return (
    <div>
      <h1 className="mb-4 text-xl font-semibold">Concept looks</h1>
      {error !== null && <p role="alert" className="mb-3">{error}</p>}

      <h2 className="mb-2 font-semibold">Concepts</h2>
      {concepts.length === 0 && <p>No concepts yet. Make one from a suggestion below.</p>}
      <ul className="mb-6 flex flex-wrap gap-3">
        {concepts.map((concept) => (
          <li key={concept.id} className="rounded border p-2">
            <Link to={`/admin/concepts/${concept.id}`} className="flex items-center gap-2">
              {concept.coverImageId !== null && (
                <img src={memesApi.getImageUrlById(concept.coverImageId)} alt="" className="h-14 w-14 rounded object-cover" />
              )}
              <span className="underline">{concept.name}</span>
              <span className="text-xs text-gray-600">{concept.kind}</span>
            </Link>
            <span className="block text-xs text-gray-600">
              {`${concept.approved} approved, ${concept.sure} sure, ${concept.possible} possible`}
            </span>
          </li>
        ))}
      </ul>

      <h2 className="mb-2 font-semibold">Suggestions</h2>
      {suggestions === null && error === null && <p role="status">Loading suggestions...</p>}
      {suggestions?.length === 0 && (
        <p>No suggestions. The batch job suggest_concept_looks fills this list, run it from the batches page.</p>
      )}
      <ul className="space-y-4">
        {suggestions?.map((suggestion) => (
          <li key={suggestion.id} aria-label={`Suggestion ${suggestion.id}`} className="rounded border p-3">
            <p className="mb-2 text-sm">
              {suggestion.suggestedName !== null && <span className="mr-2 font-semibold">{suggestion.suggestedName}</span>}
              <span>{`${suggestion.size} different images, share ${suggestion.share.toFixed(2)}`}</span>
            </p>
            {open?.id === suggestion.id ? (
              <SuggestionPanel key={open.mode} memesApi={memesApi} suggestion={suggestion} mode={open.mode} concepts={concepts}
                               onDone={(id) => navigate(`/admin/concepts/${id}`)} onCancel={() => setOpen(null)} />
            ) : (
              <>
                <ul className="flex flex-wrap gap-2">
                  {suggestion.images.map((image) => (
                    <li key={image.id}>
                      <img src={memesApi.getImageUrlById(image.id)} alt={image.filename} loading="lazy"
                           className="h-24 w-24 rounded object-cover" />
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex flex-wrap gap-3">
                  <button type="button" onClick={() => setOpen({ id: suggestion.id, mode: "new" })}
                          className="min-h-11 rounded border px-3">New concept</button>
                  <button type="button" disabled={concepts.length === 0}
                          onClick={() => setOpen({ id: suggestion.id, mode: "add" })}
                          className="min-h-11 rounded border px-3 disabled:opacity-50">Add to concept</button>
                  <button type="button" onClick={() => void dismiss(suggestion.id)}
                          className="min-h-11 rounded border px-3">Dismiss</button>
                </div>
              </>
            )}
          </li>
        ))}
      </ul>
      {hasMore && (
        <button type="button" onClick={() => void showMore()} className="mt-3 min-h-11 rounded border px-3">Show more</button>
      )}
    </div>
  )
}
