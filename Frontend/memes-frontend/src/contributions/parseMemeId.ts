const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const PAGE_ADDRESS = /\/memes\/([^/?#\s]+)/i

/** The meme id of a pasted page address (`.../memes/<id>`) or a bare id; null when it is neither. */
export function parseMemeId(input: string): string | null {
  const text = input.trim()
  if (text === "") return null
  const candidate = PAGE_ADDRESS.exec(text)?.[1] ?? text
  return UUID.test(candidate) ? candidate.toLowerCase() : null
}
