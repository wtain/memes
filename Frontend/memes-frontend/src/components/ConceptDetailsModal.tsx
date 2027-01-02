import type { Concept } from "../types/generated/all"
import type { MemesApi } from "../api/MemesApi"
import { Modal } from "./Modal"
import { ConceptDetails } from "./ConceptDetails"
import { useI18n } from "../i18n/useI18n"

type Props = {
  concept: Concept
  memesApi: MemesApi
  onClose: () => void
}

export function ConceptDetailsModal({
  concept,
  memesApi,
  onClose,
}: Props) {
  const { t } = useI18n()

  return (
    <Modal
      onClose={onClose}
      title={t("concepts.modalTitle", { name: concept.name })}
    >
      <ConceptDetails
        concept={concept}
        memesApi={memesApi}
      />
    </Modal>
  )
}