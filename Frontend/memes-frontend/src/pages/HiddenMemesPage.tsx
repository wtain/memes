import { useContext, useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { FeaturesContext } from "../features/useFeature"
import type { HiddenImage, Meme } from "../types/generated/all"
import { Button } from "../ui"

type Props = { memesApi: MemesApi }

function formatTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

/** The memes taken off prod (#343). On dev it lists the rows of the last pull, read only. */
export default function HiddenMemesPage({ memesApi }: Props) {
  const { stage } = useContext(FeaturesContext)
  const readOnly = stage !== "prod"
  const [items, setItems] = useState<HiddenImage[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let cancelled = false
    memesApi.listHiddenMemes()
      .then(page => {
        if (cancelled) return
        setItems(page.items)
        setCursor(page.nextCursor)
      })
      .catch(() => { if (!cancelled) setFailed(true) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [memesApi])

  async function act(action: () => Promise<void>) {
    setBusy(true)
    setFailed(false)
    try {
      await action()
    } catch {
      setFailed(true)
    }
    setBusy(false)
  }

  const loadMore = (from: string) => act(async () => {
    const page = await memesApi.listHiddenMemes(from)
    setItems(current => [...current, ...page.items])
    setCursor(page.nextCursor)
  })

  const unhide = (id: string) => act(async () => {
    await memesApi.unhideMeme(id)
    setItems(current => current.filter(item => item.imageId !== id))
  })

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Hidden memes</h1>
      {readOnly && <p className="text-sm text-gray-700">Memes are hidden on prod.</p>}
      {failed && <p role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-red-800">Something went wrong.</p>}
      {loading && <p className="text-sm text-gray-500">Loading…</p>}
      {!loading && !failed && items.length === 0 && cursor === null && (
        <p className="text-sm text-gray-700">Nothing is hidden.</p>
      )}
      <ul className="space-y-3">
        {items.map(item => (
          <li key={item.imageId} className="flex gap-3 rounded border bg-white p-3">
            {item.imageUrl !== null && (
              <img src={memesApi.getImageUrl({ imageUrl: item.imageUrl } as Meme)} alt="" loading="lazy"
                className="h-24 w-24 shrink-0 rounded object-cover" />
            )}
            <div className="min-w-0 flex-1 space-y-1">
              <p className="break-all font-mono text-xs text-gray-600">{item.imageId}</p>
              {item.note !== null && <p className="whitespace-pre-wrap break-words">{item.note}</p>}
              <p className="text-sm text-gray-600">
                Hidden by {item.hiddenBy ?? "an unknown account"}, {formatTime(item.hiddenAt)}
              </p>
            </div>
            {!readOnly && (
              <Button aria-label={`Unhide ${item.imageId}`} disabled={busy} onClick={() => void unhide(item.imageId)}>Unhide</Button>
            )}
          </li>
        ))}
      </ul>
      {cursor !== null && (
        <Button variant="ghost" disabled={busy} onClick={() => void loadMore(cursor)}>Load more</Button>
      )}
    </div>
  )
}
