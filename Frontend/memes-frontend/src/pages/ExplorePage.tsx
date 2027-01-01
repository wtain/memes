import { MemesList } from "../components/MemesList"
import { useI18n } from "../i18n/useI18n"
import type { MemesApi } from "../api/MemesApi"

type ExplorePageProps = {
  memesApi: MemesApi
}

export default function ExplorePage({ memesApi }: ExplorePageProps) {
  const { t } = useI18n()
  return (
    <div>
      <h1 className="text-2xl font-bold mb-4">{t("nav.explore")}</h1>

      <MemesList
        memesApi={memesApi}
      />
    </div>
  )
}
