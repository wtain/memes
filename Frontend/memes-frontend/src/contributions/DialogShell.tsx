import { useEffect, useId, type ReactNode } from "react"

type Props = { title: string; onClose: () => void; children: ReactNode }

/** A plain modal frame: closes on Escape; the listener is removed on unmount (StrictMode-safe). */
export function DialogShell({ title, onClose, children }: Props) {
  const titleId = useId()
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", onKeyDown)
    return () => document.removeEventListener("keydown", onKeyDown)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} className="w-full max-w-lg space-y-3 rounded-lg bg-white p-4 shadow-xl">
        <h2 id={titleId} className="text-lg font-semibold">{title}</h2>
        {children}
      </div>
    </div>
  )
}
