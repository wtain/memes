import { useCallback, useEffect, useRef, useState } from "react"
import { Link, useSearchParams } from "react-router-dom"
import { Button, EmptyState, MemeCardSkeleton, buttonClasses } from "../ui"
import MemeCard from "../components/MemeCard"
import { MemeDetailsModal } from "../components/MemeDetailsModal"
import { neighborsOf } from "../components/memeNeighbors"
import type { MemesApi } from "../api/MemesApi"
import type { TextKey } from "../i18n/translate"
import { useI18n } from "../i18n/useI18n"
import { loadErrorKey } from "../utils/loadErrorKey"
import type { Meme, TrendingMemeItem } from "../types/generated/all"

const PAGE_SIZE = 24
const SKELETON_COUNT = 6
const GRID_CLASSES = "grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-4"

type TrendingWindow = "all" | "30d"
type List = { window: TrendingWindow; items: TrendingMemeItem[] }

type Props = { memesApi: MemesApi }

const OPTIONS: { value: TrendingWindow; label: TextKey }[] = [
  { value: "all", label: "trending.allTime" },
  { value: "30d", label: "trending.last30" },
]

export default function TrendingMemesPage({ memesApi }: Props) {
  const [searchParams, setSearchParams] = useSearchParams()
  const { t } = useI18n()
  const timeWindow: TrendingWindow = searchParams.get("window") === "30d" ? "30d" : "all"

  const [list, setList] = useState<List>({ window: timeWindow, items: [] })
  const [nextCursor, setNextCursor] = useState<string | undefined>(undefined)
  const [hasNext, setHasNext] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<{ cause: unknown } | null>(null)
  const [selected, setSelected] = useState<Meme | null>(null)
  const requestId = useRef(0)

  // Cards of another window are never shown, even for the render before its load starts.
  const stale = list.window !== timeWindow
  const items = stale ? [] : list.items

  const load = useCallback((target: TrendingWindow, cursor?: string) => {
    const id = ++requestId.current
    setLoading(true)
    setError(null)
    if (cursor === undefined) {
      setList({ window: target, items: [] })
      setNextCursor(undefined)
      setHasNext(false)
    }
    memesApi.getTrendingMemes(PAGE_SIZE, cursor, target)
      .then(response => {
        if (id !== requestId.current) return
        setList(prev => {
          const seen = new Set(prev.items.map(entry => entry.meme.id))
          return {
            window: target,
            items: [...prev.items, ...response.items.filter(entry => !seen.has(entry.meme.id))],
          }
        })
        setNextCursor(response.nextCursor)
        setHasNext(response.hasNext)
      })
      .catch((cause: unknown) => {
        if (id === requestId.current) setError({ cause })
      })
      .finally(() => {
        if (id === requestId.current) setLoading(false)
      })
  }, [memesApi])

  // StrictMode mounts effects twice; remembering the window whose first page was requested
  // keeps each window to a single first request, while a window change loads again.
  const startedWindow = useRef<TrendingWindow | null>(null)
  useEffect(() => {
    if (startedWindow.current === timeWindow) return
    startedWindow.current = timeWindow
    load(timeWindow)
  }, [load, timeWindow])

  const choose = (value: TrendingWindow) => {
    if (value === timeWindow) return
    setSearchParams(value === "30d" ? { window: "30d" } : {})
  }

  const isLoading = loading || stale

  return (
    <div className="p-4">
      <h1 className="text-xl font-semibold mb-4">{t("nav.trendingMemes")}</h1>

      <div className="mb-4 flex gap-2" role="group" aria-label={t("trending.window")}>
        {OPTIONS.map(option => (
          <button
            key={option.value}
            aria-pressed={timeWindow === option.value}
            className={`rounded border px-4 py-2 min-h-11 ${
              timeWindow === option.value
                ? "border-amber-600 bg-amber-100 text-amber-900"
                : "border-gray-300 hover:bg-gray-50"
            }`}
            onClick={() => choose(option.value)}
          >
            {t(option.label)}
          </button>
        ))}
      </div>

      {error && !stale && (
        <div role="alert" className="mb-4 text-red-600">
          {t(loadErrorKey(error.cause, "trending.loadFailed"))}
          <Button
            size="sm"
            className="ml-3"
            onClick={() => load(timeWindow, items.length > 0 ? nextCursor : undefined)}
          >
            {t("trending.retry")}
          </Button>
        </div>
      )}

      <div className={GRID_CLASSES}>
        {items.map(({ meme, popularity, windowGain }) => (
          <div key={meme.id} className="flex flex-col gap-1">
            <MemeCard meme={meme} memesApi={memesApi} onClick={() => setSelected(meme)} />
            <div className="flex flex-wrap gap-1">
              {timeWindow === "30d" && windowGain !== undefined && (
                <span className="rounded-full bg-green-100 px-2 py-0.5 text-xs font-medium text-green-800">
                  {t("trending.gain", { gain: windowGain })}
                </span>
              )}
              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                {t("trending.popularity", { popularity })}
              </span>
            </div>
          </div>
        ))}
      </div>

      {isLoading && items.length === 0 && (
        <>
          <span role="status" className="sr-only">{t("common.loadingMore")}</span>
          <div className={GRID_CLASSES}>
            {Array.from({ length: SKELETON_COUNT }, (_, i) => <MemeCardSkeleton key={i} />)}
          </div>
        </>
      )}

      {isLoading && items.length > 0 && (
        <div className="h-10 flex items-center justify-center"><span role="status">{t("common.loadingMore")}</span></div>
      )}

      {!isLoading && !error && items.length === 0 && (
        <EmptyState
          title={t(timeWindow === "30d" ? "trending.empty30" : "trending.empty")}
          description={t("trending.emptyHint")}
          action={<Link to="/explore" className={buttonClasses()}>{t("trending.browse")}</Link>}
        />
      )}

      {!isLoading && hasNext && (
        <div className="mt-4 flex justify-center">
          <button
            className="rounded border border-gray-300 px-4 py-2 min-h-11 hover:bg-gray-50"
            onClick={() => load(timeWindow, nextCursor)}
          >
            {t("common.showMore")}
          </button>
        </div>
      )}

      {selected && (
        <MemeDetailsModal meme={selected} onClose={() => setSelected(null)} memesApi={memesApi} neighbors={neighborsOf(items.map(entry => entry.meme), selected, setSelected)} />
      )}
    </div>
  )
}
