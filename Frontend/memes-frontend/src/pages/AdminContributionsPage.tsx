import { useId, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import ReviewRow from "../contributions/review/ReviewRow"
import { useReviewQueue, type Filters } from "../contributions/review/useReviewQueue"
import { Button } from "../ui"

type Props = { memesApi: MemesApi }

/** The owner's review of suggestions pulled from prod (dev only: the admin feature hides it on a prod build). */
export default function AdminContributionsPage({ memesApi }: Props) {
  const [filters, setFilters] = useState<Filters>({ kind: "", user: "", state: "pending" })
  const queue = useReviewQueue(memesApi, filters)
  const kindId = useId()
  const userId = useId()
  const stateId = useId()

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Contributions</h1>

      <div className="flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor={kindId} className="block text-sm font-medium">Kind</label>
          <select id={kindId} className="min-h-11 rounded border px-2" value={filters.kind}
            onChange={(e) => setFilters({ ...filters, kind: e.target.value as Filters["kind"] })}>
            <option value="">All</option>
            <option value="note">Notes</option>
            <option value="flag">Flags</option>
            <option value="upload">Uploads</option>
          </select>
        </div>
        <div>
          <label htmlFor={userId} className="block text-sm font-medium">Contributor</label>
          <select id={userId} className="min-h-11 rounded border px-2" value={filters.user}
            onChange={(e) => setFilters({ ...filters, user: e.target.value })}>
            <option value="">Everyone</option>
            {queue.contributors.map((c) => (
              <option key={c.userId} value={c.userId}>{`${c.displayName ?? "Unknown contributor"}${c.disabled ? " (disabled)" : ""}`}</option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={stateId} className="block text-sm font-medium">State</label>
          <select id={stateId} className="min-h-11 rounded border px-2" value={filters.state}
            onChange={(e) => setFilters({ ...filters, state: e.target.value as Filters["state"] })}>
            <option value="pending">Waiting</option>
            <option value="decided">Decided</option>
            <option value="all">All</option>
          </select>
        </div>
      </div>

      {queue.error !== null && (
        <p role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-red-800">{queue.error}</p>
      )}
      {queue.loading && <p className="text-sm text-gray-500">Loading...</p>}
      {!queue.loading && !queue.failed && queue.items.length === 0 && (
        <p className="text-sm text-gray-700">Nothing to review.</p>
      )}
      <ul className="space-y-3">
        {queue.items.map((item) => (
          <ReviewRow key={item.id} memesApi={memesApi} item={item} onDecided={queue.replace} />
        ))}
      </ul>
      {queue.hasMore && <Button onClick={() => void queue.showMore()} disabled={queue.busy}>Show more</Button>}
    </div>
  )
}
