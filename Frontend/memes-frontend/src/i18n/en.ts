/**
 * The source catalog: dotted keys grouped by screen, `{name}` placeholders. A plural entry is picked
 * by `params.count`. Every key added here must also be added to ru.ts.
 */
export const en = {
  // common
  "common.memeCount": { one: "{count} meme", other: "{count} memes" },

  // concepts
  "concepts.modalTitle": "Concept: {name}",
} satisfies Record<string, string | { one: string; other: string }>
