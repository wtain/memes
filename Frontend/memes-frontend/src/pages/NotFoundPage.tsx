import { Link } from "react-router-dom"
import { useI18n } from "../i18n/useI18n"
import { buttonClasses, EmptyState } from "../ui"

/** Any address the router has no page for. */
export default function NotFoundPage() {
  const { t } = useI18n()
  return (
    <EmptyState
      tone="error"
      title={t("page.notFound")}
      description={t("page.notFoundHint")}
      action={<Link to="/" className={buttonClasses({ variant: "ghost" })}>{t("page.goHome")}</Link>}
    />
  )
}
