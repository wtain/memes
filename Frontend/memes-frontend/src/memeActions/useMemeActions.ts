import { useEffect, useRef, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { useI18n } from "../i18n/useI18n"
import type { Meme } from "../types/generated/all"
import { useToast, type ToastTone } from "../ui"
import type { TextKey } from "../i18n/translate"
import { canCopyImage, copyText, writeImageToClipboard, type CopyResult } from "./clipboard"
import { downloadBlob, openInNewTab } from "./download"
import { buildFileName } from "./filename"
import { ImageActionError, isAnimatedGif, toPngBlob, warmImageBlob } from "./imageBlob"
import { canShareFiles, shareImage } from "./share"

export type ActionKind = "copyImage" | "copyLink" | "download" | "share"

const DONE_MS = 1500

class AnimatedGifSignal extends Error {}

export function useMemeActions(meme: Meme, memesApi: MemesApi) {
  const toast = useToast()
  const { t } = useI18n()
  const [busy, setBusy] = useState<ActionKind | null>(null)
  const [done, setDone] = useState<ActionKind | null>(null)
  const inFlight = useRef(false)

  useEffect(() => {
    if (done === null) return
    const timer = setTimeout(() => setDone(null), DONE_MS)
    return () => clearTimeout(timer)
  }, [done])

  function report(key: TextKey, tone: ToastTone) {
    toast.show(t(key), tone)
  }

  function reportCopy(kind: ActionKind, result: CopyResult, okKey: TextKey, okTone: ToastTone) {
    if (result.kind === "copied") {
      report(okKey, okTone)
      setDone(kind)
    } else {
      report(result.reason === "blocked" ? "actions.blocked" : "actions.unsupported", "error")
    }
  }

  async function copyImage() {
    if (!canCopyImage()) {
      reportCopy("copyImage", await copyText(memesApi.getShareUrlById(meme.id)), "actions.noImageCopy", "info")
      return
    }
    // Safari: build the item and call write() with no await before it.
    const pngPromise = warmImageBlob(meme.id, memesApi.getImageUrl(meme)).then(async (blob) => {
      if (blob.type === "image/gif" && isAnimatedGif(new Uint8Array(await blob.arrayBuffer()))) {
        throw new AnimatedGifSignal()
      }
      return toPngBlob(blob)
    })
    try {
      reportCopy("copyImage", await writeImageToClipboard(pngPromise), "actions.imageCopied", "success")
    } catch (e) {
      if (e instanceof AnimatedGifSignal) {
        // This copy runs after awaited fetch work, so the click's user activation may have
        // lapsed; never report a generic failure or a success it cannot back up.
        const linkResult = await copyText(memesApi.getImageUrl(meme))
        if (linkResult.kind === "copied") {
          report("actions.animatedGif", "info")
          setDone("copyImage")
        } else {
          report("actions.animatedGifFailed", "error")
        }
      } else if (e instanceof ImageActionError) {
        report(e.reason === "network" ? "actions.network" : e.reason === "too_large" ? "actions.tooLarge" : "actions.convert", "error")
      } else {
        report("actions.unsupported", "error")
      }
    }
  }

  async function download() {
    const url = memesApi.getImageUrl(meme)
    try {
      const blob = await warmImageBlob(meme.id, url)
      downloadBlob(blob, buildFileName(meme, blob.type))
      report("actions.downloadStarted", "success")
      setDone("download")
    } catch {
      openInNewTab(url)
      report("actions.downloadFallback", "info")
    }
  }

  async function share() {
    let blob: Blob
    try {
      blob = await warmImageBlob(meme.id, memesApi.getImageUrl(meme))
    } catch {
      report("actions.network", "error")
      return
    }
    const result = await shareImage(blob, buildFileName(meme, blob.type))
    if (result.kind === "shared") setDone("share")
    else if (result.kind === "error") report("actions.shareFailed", "error")
  }

  async function execute(kind: ActionKind) {
    switch (kind) {
      case "copyImage":
        return copyImage()
      case "copyLink":
        return reportCopy("copyLink", await copyText(memesApi.getShareUrlById(meme.id)), "actions.linkCopied", "success")
      case "download":
        return download()
      case "share":
        return share()
    }
  }

  function run(kind: ActionKind) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(kind)
    execute(kind)
      .catch(() => report("actions.unsupported", "error"))
      .finally(() => {
        inFlight.current = false
        setBusy(null)
      })
  }

  function warm() {
    warmImageBlob(meme.id, memesApi.getImageUrl(meme)).catch(() => {})
  }

  return { run, busy, done, warm, canShare: canShareFiles() }
}
