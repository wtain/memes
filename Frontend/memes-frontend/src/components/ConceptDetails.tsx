import { useState } from "react"
import type { Concept, Meme } from "../types/generated/all"
import type { MemesApi } from "../api/MemesApi"
import MemeCard from "./MemeCard"
import { useNavigate } from "react-router-dom"
import { useI18n } from "../i18n/useI18n"
import { Button, EmptyState } from "../ui"
import { useFetchById } from "../utils/useFetchById"
import { loadErrorKey } from "../utils/loadErrorKey"

type Props = {
  concept: Concept
  memesApi: MemesApi
}

export function ConceptDetails({ concept, memesApi }: Props) {
  const { t } = useI18n()
  const [memes, setMemes] = useState<Meme[]>([])
  // Track which concept ID the current memes belong to so loading is derived,
  // avoiding a synchronous setState call inside the effect body.
  const [loadedForId, setLoadedForId] = useState<number | null>(null)
  const loading = loadedForId !== concept.id
  const navigate = useNavigate()
  const [failure, setFailure] = useState<{ id: number; cause: unknown } | null>(null)
  const [attempt, setAttempt] = useState(0)

  // The attempt is part of the key, so a retry asks for the same concept again.
  useFetchById(
    `${concept.id}:${attempt}`,
    () => memesApi.getTopImagesForConcept(concept.id),
    response => {
      setMemes(response.items ?? [])
      setLoadedForId(concept.id)
      setFailure(null)
    },
    cause => setFailure({ id: concept.id, cause }),
  )

  if (failure !== null && failure.id === concept.id) {
    return (
      <EmptyState
        tone="error"
        title={t(loadErrorKey(failure.cause, "list.loadFailed"))}
        action={<Button onClick={() => { setFailure(null); setAttempt(a => a + 1) }}>{t("common.tryAgain")}</Button>}
      />
    )
  }

  return (
    <div>
      {loading ? (
        <div>{t("common.loadingMore")}</div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
          {memes.map(meme => (
            <MemeCard
              key={meme.id}
              meme={meme}
              memesApi={memesApi}
              onClick={() => navigate(`/memes/${meme.id}`)}
            />
          ))}
        </div>
      )}

      {memes.length === 0 && !loading && (
        <div className="h-10 flex items-center justify-center">
          <span>{t("list.empty")}</span>
        </div>
      )}
    </div>
  )
}
