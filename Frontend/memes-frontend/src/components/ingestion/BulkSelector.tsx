import { useState } from "react"
import type { IngestionBulk } from "../../types/generated/all"

type Props = {
  bulks: IngestionBulk[]
  selectedId: string | null
  onSelect: (bulkId: string) => void
  /** Folds `sourceId` into `targetId`; the page reports a refusal through `mergeError`. */
  onMerge: (sourceId: string, targetId: string) => void
  merging: boolean
  mergeError: string | null
}

// A bulk can be folded into another open bulk only at the same stage with no job running on either
// (the server refuses anything else with a 409 and a reason; this just does not offer it).
function mergeTargetsFor(source: IngestionBulk, bulks: IngestionBulk[]): IngestionBulk[] {
  if (source.status !== "open" || source.job_running) return []
  return bulks.filter((b) => b.id !== source.id && b.status === "open" && b.stage === source.stage && !b.job_running)
}

export function BulkSelector({ bulks, selectedId, onSelect, onMerge, merging, mergeError }: Props) {
  // The target whose merge awaits a second, confirming click.
  const [confirming, setConfirming] = useState<string | null>(null)
  const selected = bulks.find((b) => b.id === selectedId) ?? null
  const targets = selected ? mergeTargetsFor(selected, bulks) : []

  return (
    <div className="mb-6">
      <div role="group" aria-label="Bulks" className="flex flex-wrap gap-3">
        {bulks.map((b) => {
          const active = b.id === selectedId
          return (
            <button
              key={b.id}
              type="button"
              aria-pressed={active}
              onClick={() => { setConfirming(null); onSelect(b.id) }}
              className={`text-left rounded-lg border px-4 py-3 shadow-sm ${active ? "border-blue-600 bg-blue-50" : "bg-white hover:bg-gray-50"}`}
            >
              <span className="block font-semibold">{b.name}</span>
              <span className="block text-xs text-gray-500">{b.stage}</span>
              <span className="block text-xs text-gray-700">
                {b.pending_count} pending
                {b.tier_remaining !== null && <> · {b.tier_remaining} to review</>}
              </span>
              {b.job_running && (
                <span className="inline-block mt-1 text-xs rounded bg-blue-100 text-blue-800 px-2 py-0.5">job running</span>
              )}
            </button>
          )
        })}
      </div>
      {targets.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm text-gray-600">
          <span>Merge {selected?.name} into…</span>
          {targets.map((t) => {
            const armed = confirming === t.id
            return (
              <button
                key={t.id}
                type="button"
                disabled={merging}
                className={`text-xs rounded px-3 py-1 text-white disabled:opacity-50 ${armed ? "bg-amber-500" : "bg-gray-600"}`}
                onClick={() => {
                  if (!armed) { setConfirming(t.id); return }
                  setConfirming(null)
                  if (selected) onMerge(selected.id, t.id)
                }}
              >
                {armed ? `Confirm merge into ${t.name}?` : `Merge into ${t.name}`}
              </button>
            )
          })}
        </div>
      )}
      {mergeError && <p className="mt-2 text-sm text-red-500">{mergeError}</p>}
    </div>
  )
}
