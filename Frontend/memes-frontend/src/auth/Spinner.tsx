import { useI18n } from "../i18n/useI18n"

export function Spinner() {
  const { t } = useI18n()
  return (
    <div role="status" aria-label={t("common.loading")} className="flex min-h-screen items-center justify-center">
      <div className="h-8 w-8 animate-spin rounded-full border-4 border-gray-300 border-t-gray-600" />
    </div>
  )
}
