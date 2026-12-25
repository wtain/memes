import { useEffect, useState } from "react"
import { ConceptRow } from "../components/ConceptRow"
import { ConceptDetailsModal } from "../components/ConceptDetailsModal"
import type { MemesApi } from "../api/MemesApi"
import type { Concept } from "../types/generated/all"
import { useI18n } from "../i18n/useI18n"

type Props = {
  memesApi: MemesApi
}

export default function ConceptsPage({ memesApi }: Props) {
  const { t } = useI18n()
  const [concepts, setConcepts] = useState<Concept[]>([])
  const [selectedConcept, setSelectedConcept] = useState<Concept | null>(null)

  useEffect(() => {
    let active = true
    memesApi.listConcepts().then(result => {
      if (active) setConcepts(result)
    })
    return () => { active = false }
  }, [memesApi])

  return (
    <div>
      <h1 className="text-2xl font-bold mb-4">{t("nav.concepts")}</h1>

      <table className="w-full border">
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
      </table>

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
