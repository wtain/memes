import { useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import type { Contribution } from "../types/generated/all"
import { GENERIC_MESSAGE, messageFor } from "./messages"

type Loaded = { items: Contribution[]; nextCursor: string | null }

/** The caller's own suggestions: the first page, "show more" by cursor, and withdraw (which reloads the first page). */
export function useContributions(memesApi: MemesApi, enabled: boolean) {
  const [loaded, setLoaded] = useState<Loaded | "failed" | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    memesApi.listMyContributions().then(
      (page) => { if (!cancelled) setLoaded({ items: page.items, nextCursor: page.nextCursor }) },
      () => { if (!cancelled) setLoaded("failed") },
    )
    return () => { cancelled = true }
  }, [memesApi, enabled, reloadKey])

  async function showMore() {
    if (loaded === null || loaded === "failed" || loaded.nextCursor === null) return
    setBusy(true)
    setError(null)
    try {
      const page = await memesApi.listMyContributions(loaded.nextCursor)
      setLoaded({ items: [...loaded.items, ...page.items], nextCursor: page.nextCursor })
    } catch (e) {
      setError(messageFor(e))
    } finally {
      setBusy(false)
    }
  }

  async function withdraw(id: string) {
    setBusy(true)
    setError(null)
    try {
      await memesApi.withdrawContribution(id)
    } catch (e) {
      setError(messageFor(e))
    } finally {
      setBusy(false)
      setReloadKey((key) => key + 1)
    }
  }

  const ready = loaded !== null && loaded !== "failed"
  return {
    items: ready ? loaded.items : [],
    hasMore: ready && loaded.nextCursor !== null,
    loading: enabled && loaded === null,
    failed: loaded === "failed",
    error: loaded === "failed" ? GENERIC_MESSAGE : error,
    busy,
    showMore,
    withdraw,
  }
}
