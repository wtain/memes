import { useContext } from "react"
import { Link, Navigate, useSearchParams } from "react-router-dom"
import { safeNext } from "../auth/safeNext"
import { Spinner } from "../auth/Spinner"
import { useAuth } from "../auth/useAuth"
import { FeaturesContext } from "../features/useFeature"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { useI18n } from "../i18n/useI18n"
import { Button } from "../ui"

export default function SignInPage() {
  const [params] = useSearchParams()
  const { status, signIn } = useAuth()
  const { t } = useI18n()
  const guestAccess = useContext(FeaturesContext).auth?.guestAccess === true
  const next = safeNext(params.get("next"))
  const error = params.get("error")
  const errorKey =
    error === "not_invited" ? "signin.notInvited" : error === "refused" ? "signin.refused" : "signin.failed"

  if (status === "loading") return <Spinner />
  if (status === "signedIn") return <Navigate to={next} replace />

  return (
    <div className="mx-auto mt-24 max-w-sm rounded-lg border bg-white p-6 text-center shadow-sm">
      <div className="absolute right-4 top-4"><LanguageSwitch /></div>
      <h1 className="mb-2 text-xl font-semibold">{t("signin.title")}</h1>
      <p className="mb-4 text-sm text-gray-600">{t(guestAccess ? "signin.guestInvitation" : "signin.invitation")}</p>
      {error !== null && (
        <p role="alert" className="mb-4 text-sm text-red-700">
          {t(errorKey)}
        </p>
      )}
      <Button variant="primary" data-testid="signin_google" onClick={() => signIn(next)}>
        {t("signin.google")}
      </Button>
      {guestAccess && (
        <p className="mt-4 text-sm">
          <Link to={next} className="text-blue-600">{t("signin.continueAsGuest")}</Link>
        </p>
      )}
      <p className="mt-4 text-sm">
        <Link to="/about" className="text-gray-500 hover:underline">{t("about.title")}</Link>
      </p>
    </div>
  )
}
