import { useState } from "react"
import { Link, useParams } from "react-router-dom"
import type { MemesApi } from "../api/MemesApi"
import { MemeNotFoundError } from "../api/errors"
import { ContributeBar } from "../contributions/ContributeBar"
import { HideMemeControl } from "../components/HideMemeControl"
import { MemeDetails } from "../components/MemeDetails"
import ProfileEditor from "../components/curator/ProfileEditor"
import type { Meme } from "../types/generated/all"
import { useFeature } from "../features/useFeature"
import { useI18n } from "../i18n/useI18n"
import { loadErrorKey } from "../utils/loadErrorKey"
import { useFetchById } from "../utils/useFetchById"
import { Button, EmptyState, Skeleton, buttonClasses } from "../ui"

type Props = {
  memesApi: MemesApi
}

type Loaded =
  | { status: "loading" }
  | { status: "error"; error: unknown }
  | { status: "ready"; meme: Meme }
  | { status: "hidden"; busy: boolean; failed: boolean }

// Keyed by `${id}:${attempt}` in MemePage, so a new id or a retry remounts it:
// state resets (no flash of the previous meme) and useFetchById's ref guard resets.
function MemeLoader({ id, memesApi, onRetry }: { id: string; memesApi: MemesApi; onRetry: () => void }) {
  const [state, setState] = useState<Loaded>({ status: "loading" })
  const curator = useFeature("curator")
  const { t } = useI18n()

  useFetchById(
    id,
    i => memesApi.getMeme(i),
    meme => setState({ status: "ready", meme }),
    error => setState({ status: "error", error }),
  )

  if (state.status === "loading") {
    return (
      <div role="status" className="max-w-5xl mx-auto">
        <span className="sr-only">{t("common.loadingMore")}</span>
        <Skeleton className="aspect-square w-full" />
        <Skeleton className="mt-4 h-5 w-1/2" />
        <Skeleton className="mt-2 h-5 w-1/3" />
      </div>
    )
  }

  if (state.status === "hidden") {
    async function undo() {
      setState({ status: "hidden", busy: true, failed: false })
      try {
        await memesApi.unhideMeme(id)
        onRetry()
      } catch {
        setState({ status: "hidden", busy: false, failed: true })
      }
    }
    return (
      <div className="max-w-5xl mx-auto">
        <EmptyState
          title={t("hide.done")}
          description={t("hide.doneHint")}
          action={
            <div className="flex items-center gap-2">
              <Button onClick={() => void undo()} disabled={state.busy}>{t("hide.undo")}</Button>
              <Link to="/admin/hidden" className={buttonClasses({ variant: "ghost" })}>{t("hide.list")}</Link>
            </div>
          }
        />
        {state.failed && <p role="alert" className="mt-2 text-center text-red-800">{t("hide.undoFailed")}</p>}
      </div>
    )
  }

  if (state.status === "error") {
    const backToExplore = <Link to="/explore" className={buttonClasses({ variant: "ghost" })}>{t("meme.backToExplore")}</Link>
    // Asking again cannot find a meme that is not there.
    if (state.error instanceof MemeNotFoundError) {
      return <EmptyState tone="error" title={t("meme.notFound")} description={t("meme.notFoundHint")} action={backToExplore} />
    }
    const titleKey = loadErrorKey(state.error, "meme.loadFailed")
    return (
      <EmptyState
        tone="error"
        title={t(titleKey)}
        description={titleKey === "meme.loadFailed" ? t("meme.loadFailedHint") : undefined}
        action={
          <div className="flex items-center gap-2">
            <Button onClick={onRetry}>{t("common.tryAgain")}</Button>
            {backToExplore}
          </div>
        }
      />
    )
  }

  const { meme } = state
  return (
    <div className="max-w-7xl mx-auto">
      <h1 className="text-2xl font-bold mb-4">
        {t("meme.title", { id: meme.id })}
      </h1>

      <MemeDetails meme={meme} memesApi={memesApi} />

      <ContributeBar memesApi={memesApi} imageId={meme.id} />

      <HideMemeControl memesApi={memesApi} imageId={meme.id}
        onHidden={() => setState({ status: "hidden", busy: false, failed: false })} />

      {curator && <ProfileEditor key={meme.id} memesApi={memesApi} imageId={meme.id} />}
    </div>
  )
}

export default function MemePage({ memesApi }: Props) {
  const { id } = useParams<{ id: string }>()
  const [attempt, setAttempt] = useState(0)

  if (id === undefined) return null

  return (
    <MemeLoader
      key={`${id}:${attempt}`}
      id={id}
      memesApi={memesApi}
      onRetry={() => setAttempt(a => a + 1)}
    />
  )
}
