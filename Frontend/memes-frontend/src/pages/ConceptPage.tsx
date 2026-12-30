import { useState } from "react"
import { useParams } from "react-router-dom"
import type { Concept } from "../types/generated/all"
import type { MemesApi } from "../api/MemesApi"
import { ConceptDetails } from "../components/ConceptDetails"
import { useFetchById } from "../utils/useFetchById"
import { useI18n } from "../i18n/useI18n"
import { Button, EmptyState } from "../ui"
import { loadErrorKey } from "../utils/loadErrorKey"

type Props = {
  memesApi: MemesApi
}

export default function ConceptPage({ memesApi }: Props) {
  const { id } = useParams<{ id: string }>()
  const { t } = useI18n()
  const numericId = id ? Number(id) : undefined

  const [concept, setConcept] = useState<Concept | null>(null)
  const [failure, setFailure] = useState<{ cause: unknown } | null>(null)
  const [attempt, setAttempt] = useState(0)

  // The attempt is part of the key, so a retry asks for the same concept again.
  useFetchById(
    numericId === undefined ? undefined : `${numericId}:${attempt}`,
    () => memesApi.getConcept(Number(id)),
    result => { setConcept(result); setFailure(null) },
    cause => setFailure({ cause }),
  )

  if (failure !== null) {
    return (
      <EmptyState
        tone="error"
        title={t(loadErrorKey(failure.cause, "concepts.loadFailed"))}
        action={<Button onClick={() => { setFailure(null); setAttempt(a => a + 1) }}>{t("common.tryAgain")}</Button>}
      />
    )
  }

  if (!concept) {
    return <div>{t("common.loadingMore")}</div>
  }

  return (
    <div className="max-w-6xl mx-auto">
      <h1 className="text-2xl font-bold mb-4">
        {t("concepts.modalTitle", { name: concept.name })}
      </h1>

      <ConceptDetails
        concept={concept}
        memesApi={memesApi}
      />
    </div>
  )
}
