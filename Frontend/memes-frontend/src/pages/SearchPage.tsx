import { useMemo } from "react"
import { useSearchParams } from "react-router-dom"
import FacetSidebar from "../components/FacetSidebar"
import { parseSearchParams, buildSearchParams } from "../utils/searchParams"
import { useState } from "react"
import type { Facet } from "../types/generated/all"
import type { MemesApi } from "../api/MemesApi"
import { MemesList } from "../components/MemesList"
import NotFoundButton from "../components/NotFoundButton"
import { useDebounce } from "../utils/useDebounce"
import { rememberSearch } from "../home/recentSearches"
import { useI18n } from "../i18n/useI18n"

type SearchPageProps = {
  memesApi: MemesApi
}


export default function SearchPage({ memesApi }: SearchPageProps) {
    const [params, setParams] = useSearchParams()
    const { t } = useI18n()

    const { query, filters } = useMemo(
      () => parseSearchParams(params),
      [params]
    )

    const [debouncedQuery, setDebouncedQuery] = useDebounce<string>(query, 300);

    const [facets, setFacets] = useState<Facet[]>([])
    const [searchId, setSearchId] = useState<string | null>(null)


    function updateSearch(
      nextQuery: string,
      nextFilters: Record<string, string[]>
    ) {
      setParams(buildSearchParams(nextQuery, nextFilters))
    }

    function handleFilterChange(facet: string, values: string[]) {
      updateSearch(query, { ...filters, [facet]: values })
    }

    return (
      <div className="flex gap-6">
        <FacetSidebar
          facets={facets}
          selected={filters}
          onFilterChange={handleFilterChange}
          onClear={() => {
            updateSearch(query, {})
          }}
        />

        <section className="flex-1">
          <input
            value={query}
            onChange={(e) =>
              updateSearch(e.target.value, filters)
            }
            onKeyDown={(e) => {
                if (e.key === "Enter") {
                  setDebouncedQuery(query);
                  rememberSearch(query);
                }
            }}
            placeholder={t("search.placeholder")}
            className="w-full mb-4 rounded-md border px-3 py-2"
          />

          <MemesList
            memesApi={memesApi}
            filter={debouncedQuery}
            onFacetsChanged={(facets: Facet[]) => {
              setFacets(facets)
            }}
            onSearchId={setSearchId}
            tagFilters={filters}
          />

          {searchId && <NotFoundButton key={searchId} memesApi={memesApi} searchId={searchId} />}

        </section>

      </div>
    )
}
