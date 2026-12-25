import type { MemeFromTextResult } from "../../reply/types"
import type { AxisExplanation } from "../../types/generated/all"
import { useI18n } from "../../i18n/useI18n"
import type { TextKey } from "../../i18n/translate"

type Props = {
  result: MemeFromTextResult
  labelOf: (axis: string, key: string) => string
}

const AXIS_NAMES: Record<string, TextKey> = {
  emotion: "reply.axis.emotion", stance: "reply.axis.stance", topic: "reply.axis.topic", tone: "reply.axis.tone",
  situation: "reply.axis.situation", lexical: "reply.axis.lexical",
}

function describe(axis: AxisExplanation, labelOf: Props["labelOf"], t: ReturnType<typeof useI18n>["t"]): string {
  if (axis.neutral) return t("reply.why.neutral")
  if (axis.axis === "situation") return t("reply.why.situation")
  if (axis.axis === "lexical") return t("reply.why.lexical")
  if (axis.matched.length === 0) return t("reply.why.noMatch")
  return axis.matched
    .map((pair) => {
      const meme = labelOf(axis.axis, pair.memeKey)
      return pair.queryKey === pair.memeKey ? meme : t("reply.why.close", { meme, query: labelOf(axis.axis, pair.queryKey) })
    })
    .join(", ")
}

export default function ExplanationPanel({ result, labelOf }: Props) {
  const { t } = useI18n()
  const { axes, situationText, useWhen } = result.explanation
  return (
    <div className="mt-2 space-y-2 rounded-md bg-gray-50 p-3 text-sm">
      <ul className="space-y-1">
        {axes.map((axis) => {
          const percent = Number.isFinite(axis.score) ? Math.max(0, Math.min(100, Math.round(axis.score * 100))) : 0
          return (
            <li key={axis.axis}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">{Object.hasOwn(AXIS_NAMES, axis.axis) ? t(AXIS_NAMES[axis.axis]) : axis.axis}</span>
                <span>
                  {percent}%<span className="sr-only">{` ${t("reply.why.score")}`}</span>
                </span>
              </div>
              <div data-testid="score-bar" className="h-1.5 rounded bg-gray-200" aria-hidden="true">
                <div className="h-1.5 rounded bg-blue-500" style={{ width: `${percent}%` }} />
              </div>
              <div className="text-gray-600">{describe(axis, labelOf, t)}</div>
            </li>
          )
        })}
      </ul>
      {situationText && <p className="text-gray-800">{situationText}</p>}
      {useWhen && <p className="text-gray-600">{useWhen}</p>}
    </div>
  )
}
