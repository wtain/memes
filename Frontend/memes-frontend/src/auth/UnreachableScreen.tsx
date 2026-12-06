import { Button } from "../ui"

export function UnreachableScreen({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="mx-auto mt-24 max-w-sm rounded-lg border bg-white p-6 text-center shadow-sm">
      <p className="mb-4 font-medium">Can't reach the server.</p>
      <Button variant="primary" onClick={onRetry}>Try again</Button>
    </div>
  )
}
