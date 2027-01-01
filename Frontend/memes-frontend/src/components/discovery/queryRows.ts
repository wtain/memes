import type { Kind } from "../../discovery/types"

export const KINDS: readonly Kind[] = ["search", "meme_text", "all"]

export function queryRowKey(item: { kind: string; query: string; tags: string[] }): string {
  return `${item.kind}|${item.query}|${item.tags.join(",")}`
}
