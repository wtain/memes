import { useCallback, useContext, useRef, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { FeaturesContext } from "../features/useFeature"
import { MAX_FILE_SIZE, MAX_SELECTED_FILES as MAX_FILES, limitsFor, planBatches } from "../upload/batches"
import {
  REVIEW_NOTICE, clientBadTypeText, clientTooLargeText, notSentText, outcomeText, renamedText, requestMessageFor, resultsOf,
  type FileResult,
} from "../upload/messages"

/** Files the answer did not mention: kept in the list so they can be sent again. */
const unconfirmedOf = (results: readonly FileResult[]) => results.filter(r => r.outcome === "unconfirmed").map(r => r.file)

const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/tiff"]

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

interface Props {
  memesApi: MemesApi
}

/**
 * Dev: the owner's upload into the ingestion inbox (POST /api/uploads). Prod (auth A6): a contributor's upload for review
 * (POST /api/contributions/uploads), sent in requests that respect the prod bounds (see upload/batches.ts). Every result and
 * refusal is a fixed text (upload/messages.ts); the server's wording never reaches the page.
 */
export default function UploadPage({ memesApi }: Props) {
  const { stage } = useContext(FeaturesContext)
  const [files, setFiles] = useState<File[]>([])
  const [dragOver, setDragOver] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [results, setResults] = useState<FileResult[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [unsent, setUnsent] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  const clearOutcome = useCallback(() => {
    setResults(null)
    setError(null)
    setUnsent(0)
  }, [])

  const addFiles = useCallback((incoming: FileList | File[]) => {
    // Copied now: an input's FileList is live and is emptied when the input is reset, possibly before React runs the updater.
    const picked = Array.from(incoming)
    clearOutcome()
    setFiles(prev => {
      const combined = [...prev]
      for (const f of picked) {
        if (combined.length >= MAX_FILES) break
        if (!combined.some(e => e.name === f.name && e.size === f.size)) {
          combined.push(f)
        }
      }
      return combined.slice(0, MAX_FILES)
    })
  }, [clearOutcome])

  const removeFile = (index: number) => {
    setFiles(prev => prev.filter((_, i) => i !== index))
    clearOutcome()
  }

  // While a request is out, the selection is frozen: files added now would be lost when the upload settles the list.
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault()
    setDragOver(false)
    if (!uploading) addFiles(e.dataTransfer.files)
  }

  const onFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files) addFiles(e.target.files)
    e.target.value = ""
  }

  const clientErrors = files.flatMap(f => {
    if (!ACCEPTED_TYPES.includes(f.type)) return [clientBadTypeText(f.name)]
    if (f.size > MAX_FILE_SIZE) return [clientTooLargeText(f.name)]
    return []
  })

  const validFiles = files.filter(
    f => ACCEPTED_TYPES.includes(f.type) && f.size <= MAX_FILE_SIZE
  )

  const upload = async () => {
    if (validFiles.length === 0) return
    setUploading(true)
    clearOutcome()
    const done: FileResult[] = []
    const sent = new Set<File>()
    try {
      // One request after the other: a refusal (daily limit, full inbox) stops the rest, which stay in the list.
      for (const batch of planBatches(validFiles, limitsFor(stage))) {
        const response = stage === "prod" ? await memesApi.uploadContributions(batch) : await memesApi.uploadMemes(batch)
        done.push(...resultsOf(batch, response))
        for (const file of batch) sent.add(file)
      }
      setFiles(unconfirmedOf(done))
    } catch (e) {
      const remaining = validFiles.filter(f => !sent.has(f))
      setError(requestMessageFor(e))
      setUnsent(remaining.length)
      setFiles([...unconfirmedOf(done), ...remaining])
    } finally {
      setResults(done.length > 0 ? done : null)
      setUploading(false)
    }
  }

  const count = (outcome: FileResult["outcome"]) => results?.filter(r => r.outcome === outcome).length ?? 0
  const notAccepted = count("invalid") + count("too_large")
  const unconfirmed = count("unconfirmed")

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <h1 className="text-2xl font-semibold">Upload Memes</h1>
      {stage === "prod" && <p className="text-gray-600">{REVIEW_NOTICE}</p>}

      <div
        className={`border-2 border-dashed rounded-lg p-10 text-center cursor-pointer transition-colors ${
          dragOver ? "border-blue-500 bg-blue-50" : "border-gray-300 bg-white hover:border-gray-400"
        }`}
        aria-disabled={uploading}
        onDragOver={e => { e.preventDefault(); if (!uploading) setDragOver(true) }}
        onDragLeave={() => setDragOver(false)}
        onDrop={onDrop}
        onClick={() => { if (!uploading) inputRef.current?.click() }}
      >
        <p className="text-gray-500">
          Drag &amp; drop images here, or <span className="text-blue-600 underline">browse</span>
        </p>
        <p className="text-sm text-gray-400 mt-1">
          JPEG, PNG, GIF, WebP, BMP, TIFF · max 20 MB each · up to {MAX_FILES} files
        </p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPTED_TYPES.join(",")}
          className="hidden"
          disabled={uploading}
          onChange={onFileInput}
        />
      </div>

      {files.length > 0 && (
        <div className="bg-white rounded-lg border divide-y">
          {files.map((f, i) => {
            const invalid = !ACCEPTED_TYPES.includes(f.type) || f.size > MAX_FILE_SIZE
            return (
              <div key={i} className={`flex items-center justify-between px-4 py-2 text-sm ${invalid ? "bg-red-50" : ""}`}>
                <span className={`truncate max-w-xs ${invalid ? "text-red-700" : "text-gray-800"}`}>{f.name}</span>
                <div className="flex items-center gap-3 shrink-0 ml-4">
                  <span className="text-gray-400">{formatBytes(f.size)}</span>
                  <button
                    onClick={() => removeFile(i)}
                    disabled={uploading}
                    className="text-gray-400 hover:text-red-500 disabled:opacity-50 disabled:cursor-not-allowed"
                    aria-label="Remove"
                  >
                    ✕
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {clientErrors.length > 0 && (
        <ul className="text-sm text-red-600 space-y-1">
          {clientErrors.map((e, i) => <li key={i}>{e}</li>)}
        </ul>
      )}

      {files.length > 0 && (
        <div className="flex items-center gap-4">
          <button
            onClick={upload}
            disabled={uploading || validFiles.length === 0}
            className="px-5 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {uploading ? "Uploading…" : `Upload ${validFiles.length} file${validFiles.length !== 1 ? "s" : ""}`}
          </button>
          <button
            onClick={() => { setFiles([]); clearOutcome() }}
            disabled={uploading}
            className="text-sm text-gray-500 hover:text-gray-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Clear all
          </button>
        </div>
      )}

      {error && (
        <div role="alert" className="bg-red-50 border border-red-200 text-red-700 rounded p-4 text-sm space-y-1">
          <p>{error}</p>
          {unsent > 0 && <p>{notSentText(unsent)}</p>}
        </div>
      )}

      {results && (
        <div className="space-y-4">
          <div role="status" className="flex gap-6 text-sm font-medium">
            <span className="text-green-700">{count("accepted")} {outcomeText("accepted", stage).toLowerCase()}</span>
            {count("duplicate") > 0 && <span className="text-gray-600">{count("duplicate")} already on the site</span>}
            {notAccepted > 0 && <span className="text-red-600">{notAccepted} not accepted</span>}
            {unconfirmed > 0 && <span className="text-amber-700">{unconfirmed} not confirmed, still in the list</span>}
          </div>

          <ul aria-label="Upload results" className="bg-white border rounded-lg divide-y">
            {results.map((r, i) => {
              const tone = r.outcome === "accepted" ? "text-green-700" : r.outcome === "duplicate" ? "text-gray-600" : "text-red-600"
              return (
                <li key={i} className="flex items-center justify-between px-4 py-2 text-sm">
                  <span className="min-w-0">
                    <span className="block text-gray-800 truncate max-w-xs">{r.file.name}</span>
                    {r.renamed && <span className="block text-xs text-amber-700">{renamedText(r.file.name, r.renamed)}</span>}
                  </span>
                  <span className="flex items-center gap-3 shrink-0 ml-4">
                    <span className="text-gray-400">{formatBytes(r.file.size)}</span>
                    <span className={tone}>{outcomeText(r.outcome, stage)}</span>
                  </span>
                </li>
              )
            })}
          </ul>
        </div>
      )}
    </div>
  )
}
