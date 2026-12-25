import type { TextKey, TextParams } from "../i18n/translate"

const SOURCE_LABELS: Record<string, TextKey> = {
  own: "popularity.source.own",
  hash_in_batch: "popularity.source.hash_in_batch",
  hash_cross_corpus: "popularity.source.hash_cross_corpus",
  ingest_tier_a: "popularity.source.ingest_tier_a",
  ingest_tier_b: "popularity.source.ingest_tier_b",
  cluster_review: "popularity.source.cluster_review",
  agent_review: "popularity.source.agent_review",
  file_duplicates: "popularity.source.file_duplicates",
  adjustment: "popularity.source.adjustment",
  comics_build: "popularity.source.comics_build",
}

/** Count as shown in the breakdown: only the adjustment is signed (+28, -4); the other sources are never negative. */
export function formatSourceCount(source: string, count: number): string {
  return source === "adjustment" && count > 0 ? `+${count}` : String(count)
}

/** Label for a breakdown source; an unknown key (a source added later) shows as is. */
export function sourceLabel(source: string, t: (key: TextKey, params?: TextParams) => string): string {
  return Object.hasOwn(SOURCE_LABELS, source) ? t(SOURCE_LABELS[source]) : source
}
