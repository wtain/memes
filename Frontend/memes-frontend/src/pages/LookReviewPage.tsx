import { useEffect, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { describeLookError } from "../looks/lookErrors"
import LookReview from "../looks/LookReview"
import type { LookConcept } from "../types/generated/all"

type Props = { memesApi: MemesApi }

export default function LookReviewPage({ memesApi }: Props) {
  const conceptId = Number(useParams().id)
  const navigate = useNavigate()
  const [concept, setConcept] = useState<LookConcept | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [name, setName] = useState("")
  const [confirm, setConfirm] = useState<"concept" | "look" | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    memesApi.getLookConcept(conceptId).then(
      (loaded) => { if (!cancelled) { setConcept(loaded); setName(loaded.name) } },
      (failure) => { if (!cancelled) setError(describeLookError(failure)) },
    )
    return () => { cancelled = true }
  }, [memesApi, conceptId])

  if (concept === null) {
    return error === null ? <p role="status">Loading concept...</p> : (
      <p role="alert">{error} <Link to="/admin/concepts" className="underline">Back to the list</Link></p>
    )
  }
  const look = concept.looks.find((l) => l.id === selected) ?? concept.looks[0]

  async function attempt(action: () => Promise<void>) {
    setError(null)
    try {
      await action()
    } catch (failure) {
      setError(describeLookError(failure))
    }
  }

  const rename = () => attempt(async () => {
    const renamed = await memesApi.renameLookConcept(conceptId, name)
    setConcept(renamed)
    setName(renamed.name)
  })

  const deleteConcept = () => attempt(async () => {
    await memesApi.deleteLookConcept(conceptId)
    navigate("/admin/concepts")
  })

  const deleteLook = (lookId: number) => attempt(async () => {
    await memesApi.deleteConceptLook(conceptId, lookId)
    setConfirm(null)
    setSelected(null)
    setConcept(await memesApi.getLookConcept(conceptId))
  })

  return (
    <div>
      <p className="mb-2 text-sm"><Link to="/admin/concepts" className="underline">Concept looks</Link></p>
      <h1 className="mb-1 text-xl font-semibold">{concept.name} <span className="text-sm text-gray-600">{concept.kind}</span></h1>
      <p className="mb-3 text-sm text-gray-600">{`${concept.approved} approved, ${concept.sure} sure, ${concept.possible} possible`}</p>

      <div className="mb-3 flex flex-wrap items-end gap-3">
        <label className="flex flex-col text-sm">Name
          <input value={name} onChange={(e) => setName(e.target.value)} className="min-h-11 rounded border px-2" />
        </label>
        <button type="button" disabled={name.trim() === "" || name === concept.name} onClick={() => void rename()}
                className="min-h-11 rounded border px-3 disabled:opacity-50">Rename</button>
        {confirm === "concept" ? (
          <>
            {/* Cancel takes the place of the first button, so a double click deletes nothing. */}
            <button type="button" onClick={() => setConfirm(null)} className="min-h-11 rounded border px-3">Cancel</button>
            <button type="button" onClick={() => void deleteConcept()} className="min-h-11 rounded border px-3">Really delete concept</button>
          </>
        ) : (
          <button type="button" onClick={() => setConfirm("concept")} className="min-h-11 rounded border px-3">Delete concept</button>
        )}
      </div>
      {error !== null && <p role="alert" className="mb-3">{error}</p>}

      {look === undefined ? <p>This concept has no looks. Add one from a suggestion.</p> : (
        <>
          <div className="mb-3 flex flex-wrap gap-2">
            {concept.looks.map((item, index) => (
              <button key={item.id} type="button" aria-pressed={item.id === look.id}
                      onClick={() => { setSelected(item.id); setConfirm(null) }}
                      className={`min-h-11 rounded border px-3 ${item.id === look.id ? "bg-blue-100" : ""}`}>{`Look ${index + 1}`}</button>
            ))}
            {confirm === "look" ? (
              <>
                <button type="button" onClick={() => setConfirm(null)} className="min-h-11 rounded border px-3">Cancel</button>
                <button type="button" onClick={() => void deleteLook(look.id)} className="min-h-11 rounded border px-3">Really delete this look</button>
                <span className="self-center text-sm">Approved images stay in the concept.</span>
              </>
            ) : (
              <button type="button" onClick={() => setConfirm("look")} className="min-h-11 rounded border px-3">Delete this look</button>
            )}
          </div>
          <LookReview key={look.id} memesApi={memesApi} conceptId={conceptId} lookId={look.id} onApplied={setConcept} />
        </>
      )}
    </div>
  )
}
