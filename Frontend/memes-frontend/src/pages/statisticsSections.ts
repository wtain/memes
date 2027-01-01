import type { TextKey } from "../i18n/translate"
import type { StatisticsResponse } from "../types/generated/all"

/** `id` identifies the cell in any language: it is the React key and what flashes. */
export type StatCell = { id: string; label: TextKey; value: string }
export type StatSection = { title: TextKey; cells: StatCell[] }
type FormatNumber = (n: number, options?: Intl.NumberFormatOptions) => string

export function buildSections(stats: StatisticsResponse, formatNumber: FormatNumber): StatSection[] {
  const n = (v: number | undefined | null) => formatNumber(v ?? 0)
  // toFixed decides the rounding; formatNumber only writes the result in the language.
  const oneDecimal = (v: number) =>
    formatNumber(Number(v.toFixed(1)), { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  const pct = (count: number | undefined, total: number | undefined) =>
    `${oneDecimal(total ? ((count ?? 0) / total) * 100 : 0)}%`

  const { memes, content } = stats
  const withoutTags = (memes.total ?? 0) - (memes.with_tags ?? 0)
  const withoutDescriptions = (memes.total ?? 0) - (memes.with_descriptions ?? 0)
  const avgTags = (memes.with_tags ?? 0) > 0
    ? oneDecimal((content.tags ?? 0) / (memes.with_tags ?? 1))
    : "—"

  // A snapshot stored before the comics block existed lacks it; the section is then left out.
  const comics: StatisticsResponse["comics"] | undefined = stats.comics

  return [
    {
      title: "nav.library",
      cells: [
        { id: "total", label: "stats.totalMemes", value: n(memes.total) },
        { id: "tagged", label: "stats.tagged", value: `${n(memes.with_tags)} (${pct(memes.with_tags, memes.total)})` },
        { id: "notTagged", label: "stats.notTagged", value: `${n(withoutTags)} (${pct(withoutTags, memes.total)})` },
        { id: "flagged", label: "stats.flagged", value: n(memes.flagged) },
        { id: "duplicateClusters", label: "stats.duplicateClusters", value: n(memes.duplicate_clusters) },
        { id: "pending", label: "stats.pending", value: n(memes.pending) },
        { id: "rejected", label: "stats.rejected", value: n(memes.rejected) },
      ],
    },
    {
      title: "stats.section.coverage",
      cells: [
        { id: "withOcr", label: "stats.withOcr", value: `${n(memes.with_ocr)} (${pct(memes.with_ocr, memes.total)})` },
        { id: "withEmbeddings", label: "stats.withEmbeddings", value: `${n(memes.with_embeddings)} (${pct(memes.with_embeddings, memes.total)})` },
        { id: "withTags", label: "stats.withTags", value: `${n(memes.with_tags)} (${pct(memes.with_tags, memes.total)})` },
        { id: "withDescriptions", label: "stats.withDescriptions", value: `${n(memes.with_descriptions)} (${pct(memes.with_descriptions, memes.total)})` },
        { id: "withoutDescriptions", label: "stats.withoutDescriptions", value: `${n(withoutDescriptions)} (${pct(withoutDescriptions, memes.total)})` },
        { id: "withConcepts", label: "stats.withConcepts", value: `${n(memes.with_concept_tags)} (${pct(memes.with_concept_tags, memes.total)})` },
        { id: "noTextClass", label: "stats.noTextClass", value: n(memes.ocr_missing_text_heavy_classification) },
        { id: "noTextEmbeddings", label: "stats.noTextEmbeddings", value: n(memes.text_heavy_missing_embeddings) },
        { id: "noLemmas", label: "stats.noLemmas", value: n(memes.embeddings_missing_lemmas) },
      ],
    },
    {
      title: "stats.section.tags",
      cells: [
        { id: "totalTags", label: "stats.totalTags", value: n(content.tags) },
        { id: "avgTags", label: "stats.avgTags", value: avgTags },
        { id: "tagCategories", label: "stats.tagCategories", value: n(content.tag_keys) },
        { id: "tagValues", label: "stats.tagValues", value: n(content.tag_values) },
        { id: "ocrBlocks", label: "stats.ocrBlocks", value: n(content.ocr_texts) },
      ],
    },
    {
      title: "stats.section.knowledge",
      cells: [
        { id: "concepts", label: "nav.concepts", value: n(content.concepts) },
        { id: "conceptSets", label: "stats.conceptSets", value: n(content.concept_image_sets) },
      ],
    },
    ...(comics ? [{
      title: "stats.section.comics",
      cells: [
        { id: "draftComics", label: "stats.draftComics", value: n(comics.draft) },
        { id: "builtComics", label: "stats.builtComics", value: n(comics.built) },
        { id: "keptPanels", label: "stats.keptPanels", value: n(comics.panelsKept) },
        { id: "retiredPanels", label: "stats.retiredPanels", value: n(comics.panelsRetired) },
        { id: "builtUnprocessed", label: "stats.builtUnprocessed", value: n(comics.builtUnprocessed) },
      ],
    } satisfies StatSection] : []),
  ]
}

export function changedCellIds(before: StatisticsResponse, after: StatisticsResponse): Set<string> {
  // Only compares values, so the language they are written in does not matter.
  const cells = (stats: StatisticsResponse) => buildSections(stats, String).flatMap(section => section.cells)
  const previous = new Map(cells(before).map(cell => [cell.id, cell.value]))
  return new Set(cells(after).filter(cell => previous.get(cell.id) !== cell.value).map(cell => cell.id))
}
