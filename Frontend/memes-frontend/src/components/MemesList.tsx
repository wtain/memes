import { useCallback, useEffect, useMemo, useState } from "react"
import { Virtuoso } from "react-virtuoso"
import MemeCard from "./MemeCard"
import { useI18n } from "../i18n/useI18n"
import { useFeature } from "../features/useFeature"
import { WorkingComicsBar } from "./comics/WorkingComicsBar"
import { MemeDetailsModal } from "./MemeDetailsModal"
import { neighborsOf } from "./memeNeighbors"
import { Button, EmptyState, MemeCardSkeleton } from "../ui"
import { useWindowedPagination, type FetchPageFn } from "../hooks/useWindowedPagination"
import { loadErrorKey } from "../utils/loadErrorKey"
import type { MemesApi } from "../api/MemesApi"
import type { Facet, Meme } from "../types/generated/all"

type MemesListProps = {
  memesApi: MemesApi
  filter?: string
  onFacetsChanged?: (facets: Facet[]) => void
  /** The id of the search_history row of the page just fetched (null for none); only text searches report one. */
  onSearchId?: (searchId: string | null) => void
  tagFilters?: Record<string, string[]>
  listUntagged?: boolean
  listFlagged?: boolean
  listNoOcr?: boolean
  listRecommendations?: boolean
}

const COLUMNS = 6
const GRID_CLASSES = "grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-4"

// Chunks `items` into rows of up to COLUMNS, aligning the first row to the item's absolute
// position in the true (unbounded) sequence -- so row boundaries stay stable and page-boundary-
// agnostic as pages are evicted from the front, matching today's seamless grid flow instead of
// visibly breaking at every page edge.
function chunkIntoAlignedRows(items: Meme[], globalStart: number): Meme[][] {
  const rows: Meme[][] = []
  if (items.length === 0) return rows
  const offset = ((globalStart % COLUMNS) + COLUMNS) % COLUMNS
  const firstRowSize = Math.min(COLUMNS - offset, items.length)
  rows.push(items.slice(0, firstRowSize))
  for (let i = firstRowSize; i < items.length; i += COLUMNS) {
    rows.push(items.slice(i, i + COLUMNS))
  }
  return rows
}

// True when the user narrowed the list with a text query or at least one selected tag value, so an
// empty result means "nothing matched" rather than "nothing exists".
function hasActiveFilter(filter: string | undefined, tagFilters: Record<string, string[]> | undefined): boolean {
  if (filter && filter.length > 0) return true
  return Object.values(tagFilters ?? {}).some(values => values.length > 0)
}

export function MemesList({ memesApi, filter, onFacetsChanged, onSearchId, tagFilters, listUntagged, listFlagged, listNoOcr, listRecommendations }: MemesListProps) {
  const comicsOn = useFeature("comics")
  const { t } = useI18n()
  const [selectedMeme, setSelectedMeme] = useState<Meme | null>(null)

  const fetchPage: FetchPageFn = useCallback(async (cursor) => {
    if (filter && filter.length > 0 && filter.length < 2) {
      onSearchId?.(null)
      return { items: [], hasNext: false }
    }

    const tags = tagFilters
      ? Object.entries(tagFilters).flatMap(([name, values]) =>
          values.map(value => ({ category: name, name: value }))
        )
      : []

    let response
    if (listUntagged) {
      response = await memesApi.iterateUntaggedMemes(21, cursor)
    } else if (listFlagged) {
      response = await memesApi.iterateFlaggedMemes(40, cursor)
    } else if (listNoOcr) {
      response = await memesApi.iterateNoOcrMemes(21, cursor)
    } else if (listRecommendations) {
      response = await memesApi.getRecommendations(filter, 36, cursor)
    } else {
      response = await memesApi.searchMemes({ cursor, limit: 36, query: filter, tags })
      onSearchId?.(response.searchId ?? null)
    }

    if (onFacetsChanged) onFacetsChanged(response.facets ?? [])

    return {
      items: (response.items ?? []).map(item => ({ ...item, text: item.text || [], tags: item.tags || [] })),
      nextCursor: response.nextCursor,
      hasNext: response.hasNext,
    }
  }, [filter, tagFilters, memesApi, onFacetsChanged, onSearchId, listUntagged, listFlagged, listNoOcr, listRecommendations])

  const resetKey = `${filter ?? ""}:${JSON.stringify(tagFilters ?? {})}:${listUntagged}:${listFlagged}:${listNoOcr}:${listRecommendations}`

  const { items, firstItemIndex, hasMoreForward, hasMoreBackward, loading, error, failure, retry, loadForward, loadBackward } = useWindowedPagination({
    fetchPage,
    resetKey,
  })

  // MemesList never has an initialCursor to resume from (only MemesDuplicatesList does), so
  // every fresh, uncursored fetch -- i.e. every resetKey change (filter/tag/list-type switch) --
  // should scroll back to the top, matching the pre-rewrite behavior.
  useEffect(() => {
    window.scrollTo({ top: 0 })
  }, [resetKey])

  // The hook always resets `firstItemIndex` back to the same starting constant on every
  // `resetKey` change, so a value captured once here on the component's first render stays valid
  // across all future resets -- useState's initializer argument is only consulted on the initial
  // render, so this is a one-time capture despite being called on every render. Chunking relative
  // to this baseline (rather than the raw absolute index) makes the delta start at exactly 0 on a
  // fresh mount -- always producing a full first row of COLUMNS -- regardless of what that
  // starting constant happens to be mod COLUMNS.
  const [baselineFirstItemIndex] = useState(firstItemIndex)

  const rows = useMemo(
    () => chunkIntoAlignedRows(items, firstItemIndex - baselineFirstItemIndex),
    [items, firstItemIndex, baselineFirstItemIndex]
  )
  const rowFirstItemIndex = Math.floor((firstItemIndex - baselineFirstItemIndex) / COLUMNS)

  // An evicted meme (not in `items`) gets no neighbours; stepping close to the loaded end asks for more.
  const neighbors = selectedMeme
    ? neighborsOf(items, selectedMeme, setSelectedMeme, index => {
        if (hasMoreForward && index >= items.length - 2) loadForward()
      })
    : undefined

  return (
    <div aria-busy={loading && items.length === 0 ? true : undefined}>
      {!listFlagged && comicsOn && <WorkingComicsBar />}
      {loading && items.length === 0 && (
        <>
          <span role="status" className="sr-only">{t("common.loadingMore")}</span>
          <div className={GRID_CLASSES}>
            {Array.from({ length: COLUMNS }, (_, i) => <MemeCardSkeleton key={i} />)}
          </div>
        </>
      )}
      <Virtuoso
        useWindowScroll
        firstItemIndex={rowFirstItemIndex}
        data={rows}
        startReached={() => { if (hasMoreBackward) loadBackward() }}
        endReached={() => { if (hasMoreForward) loadForward() }}
        itemContent={(_index, row) => (
          <div className={GRID_CLASSES}>
            {row.map(meme => (
              <MemeCard key={meme.id} meme={meme} memesApi={memesApi} onClick={() => setSelectedMeme(meme)} comicsAction={!listFlagged} />
            ))}
          </div>
        )}
      />

      {selectedMeme && (
        <MemeDetailsModal meme={selectedMeme} onClose={() => setSelectedMeme(null)} memesApi={memesApi} neighbors={neighbors} />
      )}

      {loading && items.length > 0 && (
        <div className="h-10 flex items-center justify-center"><span role="status">{t("common.loadingMore")}</span></div>
      )}

      {error && items.length === 0 && (
        <EmptyState tone="error" title={t(loadErrorKey(failure, "list.loadFailed"))} action={<Button onClick={retry}>{t("common.tryAgain")}</Button>} />
      )}

      {error && items.length > 0 && (
        <div role="alert" className="flex items-center justify-center gap-3 py-4 text-sm">
          <span>{t(loadErrorKey(failure, "list.loadFailed"))}</span>
          <Button onClick={retry}>{t("common.tryAgain")}</Button>
        </div>
      )}

      {items.length === 0 && !loading && !error && (
        hasActiveFilter(filter, tagFilters)
          ? <EmptyState title={t("list.noMatch")} description={t("list.noMatchHint")} />
          : <EmptyState title={t("list.empty")} />
      )}
    </div>
  )
}
