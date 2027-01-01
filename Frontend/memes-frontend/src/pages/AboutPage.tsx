import { useContext } from "react"
import { Link } from "react-router-dom"
import { FeaturesContext } from "../features/useFeature"
import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { useI18n } from "../i18n/useI18n"

/** Open to anyone, signed in or not: what the site is and what it records about searches. */
export default function AboutPage() {
  const { t } = useI18n()
  const guestAccess = useContext(FeaturesContext).auth?.guestAccess === true

  return (
    <div className="mx-auto mt-24 max-w-sm rounded-lg border bg-white p-6 text-center shadow-sm">
      <div className="absolute right-4 top-4"><LanguageSwitch /></div>
      <h1 className="mb-4 text-xl font-semibold">{t("about.title")}</h1>
      <div className="mb-4 space-y-2 text-sm text-gray-600">
        <p>{t("about.what")}</p>
        {guestAccess && <p>{t("about.browsing")}</p>}
        <p>{t("about.recording")}</p>
        <p>{t("about.noPersonal")}</p>
        <p>{t("about.accounts")}</p>
      </div>
      <Link to="/" className="text-sm text-blue-600">{t("nav.home")}</Link>
    </div>
  )
}
