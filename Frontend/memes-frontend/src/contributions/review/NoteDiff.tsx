import { diffWords } from "./diffWords"

/** The proposal against the live note. Both strings are untrusted text: rendered as React text, never as markup. */
export default function NoteDiff({ before, after }: { before: string; after: string }) {
  const parts = diffWords(before, after)
  return (
    <p role="group" className="whitespace-pre-wrap break-words text-sm" aria-label="Changes">
      {parts.map((part, index) => {
        const space = index > 0 ? " " : ""
        if (part.kind === "del") return <span key={index}>{space}<del className="bg-red-100 text-red-800">{part.text}</del></span>
        if (part.kind === "add") return <span key={index}>{space}<ins className="bg-green-100 text-green-800 no-underline">{part.text}</ins></span>
        return <span key={index}>{space}{part.text}</span>
      })}
    </p>
  )
}
