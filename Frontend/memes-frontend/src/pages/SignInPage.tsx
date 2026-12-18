import { Navigate, useSearchParams } from "react-router-dom"
import { safeNext } from "../auth/safeNext"
import { Spinner } from "../auth/Spinner"
import { useAuth } from "../auth/useAuth"
import { Button } from "../ui"

export default function SignInPage() {
  const [params] = useSearchParams()
  const { status, signIn } = useAuth()
  const next = safeNext(params.get("next"))
  const error = params.get("error")

  if (status === "loading") return <Spinner />
  if (status === "signedIn") return <Navigate to={next} replace />

  return (
    <div className="mx-auto mt-24 max-w-sm rounded-lg border bg-white p-6 text-center shadow-sm">
      <h1 className="mb-2 text-xl font-semibold">Sign in</h1>
      <p className="mb-4 text-sm text-gray-600">Access is by invitation.</p>
      {error !== null && (
        <p role="alert" className="mb-4 text-sm text-red-700">
          {error === "not_invited" ? "This account is not invited." : "Sign-in failed. Try again."}
        </p>
      )}
      <Button variant="primary" data-testid="signin_google" onClick={() => signIn(next)}>
        Sign in with Google
      </Button>
    </div>
  )
}
