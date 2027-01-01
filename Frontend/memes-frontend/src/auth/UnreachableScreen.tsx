import { LanguageSwitch } from "../i18n/LanguageSwitch"
import { useI18n } from "../i18n/useI18n"
import { Button } from "../ui"

export function UnreachableScreen({ onRetry }: { onRetry: () => void }) {
  const { t } = useI18n()
  return (
    <div className="mx-auto mt-24 max-w-sm rounded-lg border bg-white p-6 text-center shadow-sm">
      <div className="absolute right-4 top-4"><LanguageSwitch /></div>
      <p className="mb-4 font-medium">{t("unreachable.message")}</p>
      <Button variant="primary" onClick={onRetry}>{t("common.tryAgain")}</Button>
    </div>
  )
}
