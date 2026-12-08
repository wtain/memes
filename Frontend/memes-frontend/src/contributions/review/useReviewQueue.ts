import { useEffect, useState } from "react"
import type { MemesApi } from "../../api/MemesApi"
import type { ContributionContributor, ContributionReviewItem } from "../../types/generated/all"
import { GENERIC_MESSAGE } from "../messages"
import { reviewMessageFor } from "./messages"

export type Filters = { kind: "" | "note" | "flag" | "upload"; user: string; state: "pending" | "decided" | "all" }

type Loaded = { key: string; items: ContributionReviewItem[]; nextCursor: string | null; failed: boolean }

function paramsOf(filters: Filters, cursor?: string) {
  const params: { kind?: "note" | "flag" | "upload"; user?: string; state: Filters["state"]; cursor?: string } = { state: filters.state }
  if (filters.kind !== "") params.kind = filters.kind
  if (filters.user !== "") params.user = filters.user
  if (cursor !== undefined) params.cursor = cursor
  return params
}

/** Append a page; a row already listed (decided between two page loads) is shown once, with the newer data. */
function mergePage(items: ContributionReviewItem[], next: ContributionReviewItem[]): ContributionReviewItem[] {
  const fresh = new Map(next.map((item) => [item.id, item]))
  const merged = items.map((item) => fresh.get(item.id) ?? item)
  const known = new Set(items.map((item) => item.id))
  return [...merged, ...next.filter((item) => !known.has(item.id))]
}

/** The owner's review queue: the first page per filter set, "show more" by cursor, the contributor list and in-place row updates. */
export function useReviewQueue(memesApi: MemesApi, filters: Filters) {
  const { kind, user, state } = filters
  const key = `${kind}|${user}|${state}`
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [contributors, setContributors] = useState<ContributionContributor[]>([])
  const [error, setError] = useState<{ key: string; message: string } | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    memesApi.listContributionReview(paramsOf({ kind, user, state })).then(
      (page) => { if (!cancelled) setLoaded({ key, items: page.items, nextCursor: page.nextCursor, failed: false }) },
      () => { if (!cancelled) setLoaded({ key, items: [], nextCursor: null, failed: true }) },
    )
    return () => { cancelled = true }
  }, [memesApi, key, kind, user, state])

  useEffect(() => {
    let cancelled = false
    memesApi.listContributionContributors().then(
      (list) => { if (!cancelled) setContributors(list) },
      () => { /* the filter just stays without names */ },
    )
    return () => { cancelled = true }
  }, [memesApi])

  const current = loaded !== null && loaded.key === key ? loaded : null

  async function showMore() {
    if (current === null || current.nextCursor === null) return
    setBusy(true)
    setError(null)
    try {
      const page = await memesApi.listContributionReview(paramsOf(filters, current.nextCursor))
      // A result for filters that are no longer current is dropped.
      setLoaded((previous) => previous?.key !== key ? previous : { key, items: mergePage(previous.items, page.items), nextCursor: page.nextCursor, failed: false })
    } catch (e) {
      setError({ key, message: reviewMessageFor(e) })
    } finally {
      setBusy(false)
    }
  }

  function replace(updated: ContributionReviewItem) {
    setLoaded((previous) => previous === null ? previous : { ...previous, items: previous.items.map((i) => (i.id === updated.id ? updated : i)) })
  }

  return {
    items: current?.items ?? [],
    contributors,
    loading: current === null,
    failed: current?.failed ?? false,
    hasMore: current?.nextCursor != null,
    error: current?.failed ? GENERIC_MESSAGE : error?.key === key ? error.message : null,
    busy,
    showMore,
    replace,
  }
}
