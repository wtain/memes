import { useEffect, useId, useRef, type ReactNode } from "react"

type Props = { title: string; onClose: () => void; children: ReactNode }

const FOCUSABLE = "a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])"

/**
 * A modal frame: focus moves in on open, Tab and Shift+Tab stay inside, Escape closes, and focus goes back to
 * the element that had it before. All of it lives in one effect with a cleanup, so a StrictMode double mount is safe.
 */
export function DialogShell({ title, onClose, children }: Props) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const onCloseRef = useRef(onClose)

  // The latest onClose, so the focus effect below runs once per mount whatever the parent passes.
  useEffect(() => { onCloseRef.current = onClose }, [onClose])

  useEffect(() => {
    const dialog = dialogRef.current
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const focusables = () => (dialog === null ? [] : Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE)))
    const first = focusables()[0]
    if (first !== undefined) first.focus()
    else dialog?.focus()

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        onCloseRef.current()
        return
      }
      if (e.key !== "Tab" || dialog === null) return
      const items = focusables()
      if (items.length === 0) {
        e.preventDefault()
        dialog.focus()
        return
      }
      const firstItem = items[0]
      const lastItem = items[items.length - 1]
      const active = document.activeElement
      if (e.shiftKey && (active === firstItem || !dialog.contains(active))) {
        e.preventDefault()
        lastItem.focus()
      } else if (!e.shiftKey && (active === lastItem || !dialog.contains(active))) {
        e.preventDefault()
        firstItem.focus()
      }
    }
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("keydown", onKeyDown)
      if (previous !== null && document.contains(previous)) previous.focus()
    }
  }, [])

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby={titleId} className="w-full max-w-lg space-y-3 rounded-lg bg-white p-4 shadow-xl">
        <h2 id={titleId} className="text-lg font-semibold">{title}</h2>
        {children}
      </div>
    </div>
  )
}
