import { useId, useRef, useState } from "react"
import { TagList } from "./TagList"
import { CardComicsAction } from "./comics/CardComicsAction"
import { MemeActions } from "./MemeActions"
import { useHoverZoom, ZOOM_SCALE } from "./useHoverZoom"
import { useI18n } from "../i18n/useI18n"
import { useFeature } from "../features/useFeature"
import { Badge, Button, Card, FlagIcon } from "../ui"
import type { MemesApi } from "../api/MemesApi"
import type { Meme } from "../types/generated/all"

type Props = {
  meme: Meme
  memesApi: MemesApi
  onClick?: () => void
  variant?: "square" | "full"
  selectable?: boolean
  selected?: boolean
  onToggleSelect?: () => void
  isKeeper?: boolean
  onSetKeeper?: () => void
  similarity?: number
  /** Shows the "Add to comics" button; needs a router (it can link to the editor). */
  comicsAction?: boolean
  /** Target of the image link (default /memes/:id). A plain click still runs onClick. */
  href?: string
}

const REVEAL_VISIBILITY = "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100"
const REVEAL = `${REVEAL_VISIBILITY} motion-safe:transition-opacity motion-safe:duration-150`
// The actions also counter-scale with the card zoom: one transition (and the card's duration) keeps them in step.
const ACTIONS_REVEAL = `${REVEAL_VISIBILITY} motion-safe:transition-[opacity,transform] motion-safe:duration-200`

export default function MemeCard({ meme, memesApi, onClick, variant = "square", selectable = false, selected = false, onToggleSelect, isKeeper = false, onSetKeeper, similarity, comicsAction = false, href }: Props) {
  const curator = useFeature("curator")
  const comicsOn = useFeature("comics")
  const { t } = useI18n()
  const [showText, setShowText] = useState(false)
  const [isFlagged, setIsFlagged] = useState(meme.flagged ?? false)
  const [copied, setCopied] = useState(false)
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const descriptionId = useId()
  const { attach, zoomed, shift, onPointerEnter, onPointerLeave, onBlur, cancel } = useHoverZoom(meme.id, !selectable)  // a Select row must not move away from the pointer

  const textLines = meme.text ?? []
  const description = textLines.join(" ").slice(0, 120)
  const showFlag = curator
  const showComics = comicsAction && comicsOn
  const showBar = showFlag || showComics

  function copyId() {
    navigator.clipboard.writeText(meme.id).then(() => {
      setCopied(true)
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
      copyTimerRef.current = setTimeout(() => setCopied(false), 1000)
    })
  }

  function toggleFlag() {
    if (isFlagged) {
      memesApi.unmarkImageIsFlagged(meme.id).then(() => setIsFlagged(false))
    } else {
      memesApi.markImageIsFlagged(meme.id).then(() => setIsFlagged(true))
    }
  }

  function onImageClick(e: React.MouseEvent<HTMLAnchorElement>) {
    if (showText || !onClick) return
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    onClick()
  }

  return (
    <Card
      interactive
      data-testid="card-root"
      ref={attach}
      onPointerEnter={onPointerEnter}
      onPointerLeave={onPointerLeave}
      onBlur={onBlur}
      onClickCapture={cancel}
      style={zoomed ? { transform: `translate(${shift.x}px, ${shift.y}px) scale(${ZOOM_SCALE})` } : undefined}
      className={`group relative flex h-full flex-col motion-safe:transition-[transform,box-shadow]! motion-safe:duration-200 ${zoomed ? "z-30 shadow-card-hover" : ""} ${curator && isFlagged ? "ring-2! ring-danger!" : ""}`}
    >
      <div className="relative">
        <a href={href ?? `/memes/${meme.id}`} onClick={onImageClick} className="block focus-visible:outline-offset-[-2px]">
          <img
            src={memesApi.getImageUrl(meme)}
            alt={t("card.imageAlt")}
            aria-describedby={description ? descriptionId : undefined}
            className={`w-full object-cover ${variant === "square" ? "aspect-square" : ""}`}
            loading="lazy"
          />
        </a>
        {description && <span id={descriptionId} className="sr-only">{description}</span>}

        {curator && isFlagged && (
          <Badge tone="danger" className="absolute left-2 top-2">Flagged</Badge>
        )}

        <div
          data-testid="card-actions"
          style={zoomed ? { transform: `scale(${1 / ZOOM_SCALE})` } : undefined}
          className={`absolute right-2 top-2 origin-top-right flex max-w-[calc(100%-1rem)] flex-col items-end gap-1 rounded-md bg-scrim has-[[data-keep-visible]]:opacity-100 ${ACTIONS_REVEAL}`}
        >
          <MemeActions meme={meme} memesApi={memesApi} layout="bar" />
          {showBar && (
            <div role="group" aria-label="Curator actions" className="flex flex-wrap items-center justify-end gap-1">
              {showFlag && (
                <Button
                  iconOnly
                  size="sm"
                  variant="ghost"
                  pressed={isFlagged}
                  aria-label="Flag"
                  title="Flag: this image will be moved out of the library"
                  className={isFlagged ? "text-on-danger! bg-danger!" : "text-white! hover:bg-white/20"}
                  onClick={toggleFlag}
                >
                  <FlagIcon />
                </Button>
              )}
              {showComics && <CardComicsAction memesApi={memesApi} imageId={meme.id} compact />}
            </div>
          )}
        </div>

        {textLines.length > 0 && (
          <Button
            size="sm"
            variant="ghost"
            className={`absolute bottom-2 right-2 bg-scrim text-white! hover:bg-black/70 ${REVEAL}`}
            onClick={e => { e.stopPropagation(); cancel(); setShowText(true) }}
          >
            OCR
          </Button>
        )}

        {showText && (
          <div
            role="button"
            tabIndex={0}
            className="absolute inset-0 bg-black/70 p-3 text-sm text-white overflow-y-auto cursor-pointer"
            onClick={e => { e.stopPropagation(); setShowText(false) }}
            onKeyDown={e => {
              if (e.key === "Enter" || e.key === " " || e.key === "Escape") {
                e.preventDefault()
                setShowText(false)
              }
            }}
          >
            <div className="font-semibold mb-2">OCR <span className="text-xs font-normal opacity-60">{t("card.closeHint")}</span></div>
            <ul className="space-y-1">
              {textLines.map((line, i) => (
                <li key={i} className="opacity-90">{line}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {meme.clusterId != null && (
        <div className="px-4 py-1 text-xs text-gray-500 border-b flex items-center gap-2">
          <span>{t("card.cluster", { id: meme.clusterId })}</span>
          <button
            onClick={copyId}
            className="hover:text-gray-800 transition-colors cursor-pointer"
            title={t("card.copyId")}
          >🔗</button>
          <span className={`transition-opacity duration-500 ${copied ? "opacity-100" : "opacity-0"}`}>
            {t("card.copied")}
          </span>
        </div>
      )}
      {selectable && (
        <div className="px-4 py-1 flex items-center gap-3 border-b">
          <label className="flex items-center gap-1 text-xs" title="Include this image in the action buttons under the row">
            <input
              type="checkbox"
              aria-label="Select"
              checked={selected}
              onChange={() => onToggleSelect?.()}
            />
            Select
          </label>
          {selected && (
            <label className="flex items-center gap-1 text-xs" title="The image to keep: the other selected images get flagged as its duplicates">
              <input
                type="radio"
                name={`keeper-${meme.clusterId ?? "unknown"}`}
                aria-label="Keeper"
                checked={isKeeper}
                onChange={() => onSetKeeper?.()}
              />
              Keeper (best)
            </label>
          )}
        </div>
      )}
      {similarity != null && (
        <div
          className="px-4 py-1 text-xs text-gray-500 border-b"
          title="Highest OCR-caption overlap with any currently-selected sibling in this cluster"
        >
          Caption match: {Math.round(similarity * 100)}%
        </div>
      )}
      <div data-testid="card-footer" className="mt-auto flex h-10 items-center overflow-hidden px-2">
        <TagList tags={meme.tags ?? []} variant="compact" />
      </div>
    </Card>
  )
}
