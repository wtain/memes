import { Link } from "react-router-dom"
import { useFeature } from "../features/useFeature"
import { useI18n } from "../i18n/useI18n"
import { Card, buttonClasses } from "../ui"

export function ReplyShortcut() {
  const visible = useFeature("reply")
  const { t } = useI18n()
  if (!visible) return null
  return (
    <Card padded className="mt-6 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <p className="text-base font-semibold text-fg">{t("home.replyTitle")}</p>
        <p className="text-sm text-fg-muted">{t("home.replyHint")}</p>
      </div>
      <Link to="/reply" className={buttonClasses({ variant: "secondary", className: "w-full sm:w-auto" })}>
        {t("home.replyOpen")}
      </Link>
    </Card>
  )
}
