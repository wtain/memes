import { useEffect, useState } from "react"
import { ConceptRow } from "../components/ConceptRow"
import { ConceptDetailsModal } from "../components/ConceptDetailsModal"
import type { MemesApi } from "../api/MemesApi"
import type { Concept } from "../types/generated/all"
import { useI18n } from "../i18n/useI18n"
import { Button, EmptyState } from "../ui"
import { loadErrorKey } from "../utils/loadErrorKey"

type Props = {
  memesApi: MemesApi
}

export default function ConceptsPage({ memesApi }: Props) {
  const { t } = useI18n()
  const [concepts, setConcepts] = useState<Concept[]>([])
  const [selectedConcept, setSelectedConcept] = useState<Concept | null>(null)
  const [failure, setFailure] = useState<{ cause: unknown } | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    memesApi.listConcepts().then(
      result => { if (active) setConcepts(result) },
      (cause: unknown) => { if (active) setFailure({ cause }) },
    )
    return () => { active = false }
  }, [memesApi, attempt])

  function retry() {
    setFailure(null)
    setAttempt(a => a + 1)
  }

  return (
    <div>
      <h1 className="text-2xl font-bold mb-4">{t("nav.concepts")}</h1>

      {failure !== null && (
        <EmptyState
          tone="error"
          title={t(loadErrorKey(failure.cause, "concepts.loadFailed"))}
          action={<Button onClick={retry}>{t("common.tryAgain")}</Button>}
        />
      )}

      {failure === null && <table className="w-full border">
        <thead>
          <tr className="text-left bg-gray-100">
            <th className="p-3">{t("details.conceptId")}</th>
            <th className="p-3">{t("details.conceptName")}</th>
          </tr>
        </thead>

        <tbody>
          {concepts.map(concept => (
            <ConceptRow
              key={concept.id}
              concept={concept}
              onClick={() => setSelectedConcept(concept)}
            />
          ))}
        </tbody>
      </table>}

      {selectedConcept && (
        <ConceptDetailsModal
          concept={selectedConcept}
          memesApi={memesApi}
          onClose={() => setSelectedConcept(null)}
        />
      )}
    </div>
  )
}
