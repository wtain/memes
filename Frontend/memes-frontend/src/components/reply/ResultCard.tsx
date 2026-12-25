import { useId, useState } from "react"
import type { MemesApi } from "../../api/MemesApi"
import type { Grade, MemeFromTextResult } from "../../reply/types"
import { useI18n } from "../../i18n/useI18n"
import MemeCard from "../MemeCard"
import ExplanationPanel from "./ExplanationPanel"
import RatingBar from "./RatingBar"
import type { RatingBarEvent } from "./RatingBar"

type Props = {
  result: MemeFromTextResult
  memesApi: MemesApi
  labelOf: (axis: string, key: string) => string
  onOpen: () => void
  rating?: { grade: Grade | null; event: RatingBarEvent; onRate: (grade: Grade | null) => void }
}

export default function ResultCard({ result, memesApi, labelOf, onOpen, rating }: Props) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const similar = (result.clusterSize ?? 1) - 1

  return (
    <div className="flex flex-col">
      <MemeCard meme={result.meme} memesApi={memesApi} onClick={onOpen} />
      <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
        {similar > 0 && <span className="rounded bg-gray-200 px-2 py-0.5">{t("reply.card.similar", { count: similar })}</span>}
        {!result.axisPath && <span className="rounded bg-yellow-100 px-2 py-0.5">{t("reply.card.wordsOnly")}</span>}
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((o) => !o)}
          className="min-h-11 text-blue-600 hover:underline"
        >
          {t("reply.card.why")}
        </button>
      </div>
      {rating && <RatingBar grade={rating.grade} event={rating.event} onRate={rating.onRate} />}
      {open && (
        <div id={panelId}>
          <ExplanationPanel result={result} labelOf={labelOf} />
        </div>
      )}
    </div>
  )
}
