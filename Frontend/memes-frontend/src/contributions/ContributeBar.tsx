import { useCallback, useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { useFeature } from "../features/useFeature"
import type { ContributionContext } from "../types/generated/all"
import { Button } from "../ui"
import SuggestFlagDialog from "./SuggestFlagDialog"
import SuggestNoteDialog from "./SuggestNoteDialog"

type Props = { memesApi: MemesApi; imageId: string }
type Open = "note" | "flag" | null

/** The two suggestion buttons of the meme page: shown where contributions are made (prod, contributor) and the curator panel is not. */
export function ContributeBar({ memesApi, imageId }: Props) {
  const contribute = useFeature("contribute")
  const curator = useFeature("curator")
  if (!contribute || curator) return null
  return <Buttons memesApi={memesApi} imageId={imageId} />
}

function Buttons({ memesApi, imageId }: Props) {
  const [context, setContext] = useState<ContributionContext | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [open, setOpen] = useState<Open>(null)
  const [sent, setSent] = useState(false)

  useEffect(() => {
    let cancelled = false
    memesApi.getContributionContext(imageId).then(
      (loaded) => { if (!cancelled) setContext(loaded) },
      () => { if (!cancelled) setContext(null) },
    )
    return () => { cancelled = true }
  }, [memesApi, imageId, reloadKey])

  const close = useCallback(() => setOpen(null), [])
  const onSent = useCallback(() => {
    setOpen(null)
    setSent(true)
    setReloadKey((key) => key + 1)
  }, [])

  return (
    <section aria-label="Suggestions" className="mt-4 flex flex-wrap items-center gap-2">
      <Button onClick={() => { setSent(false); setOpen("note") }} disabled={context === null}>Suggest a note</Button>
      <Button onClick={() => { setSent(false); setOpen("flag") }} disabled={context === null}>Suggest a flag</Button>
      {sent && <p role="status" className="text-sm text-gray-700">Suggestion sent.</p>}
      {open === "note" && context !== null && (
        <SuggestNoteDialog memesApi={memesApi} imageId={imageId} context={context} onClose={close} onSent={onSent} />
      )}
      {open === "flag" && context !== null && (
        <SuggestFlagDialog memesApi={memesApi} imageId={imageId} pendingFlag={context.pendingFlag} onClose={close} onSent={onSent} />
      )}
    </section>
  )
}
