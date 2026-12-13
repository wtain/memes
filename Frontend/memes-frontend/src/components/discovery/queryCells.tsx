import { Link } from "react-router-dom"
import { searchLink } from "../../discovery/format"
import type { Kind } from "../../discovery/types"

type QueryItem = { kind: Kind; query: string; tags: string[] }

/** The leading Query, Tags and Kind cells of a row in the queries and misses tables. */
export function QueryCells({ item }: { item: QueryItem }) {
  return (
    <>
      <td className="p-2">{item.query || "(no text)"}</td>
      <td className="p-2">
        <div className="flex flex-wrap gap-1">
          {item.tags.map((tag) => <span key={tag} className="rounded bg-gray-100 px-1.5 text-xs">{tag}</span>)}
        </div>
      </td>
      <td className="p-2">{item.kind}</td>
    </>
  )
}

/** The trailing cell: a link that runs the search again, when there is something to search for. */
export function SearchLinkCell({ item }: { item: QueryItem }) {
  const link = item.query !== "" || item.tags.length > 0 ? searchLink(item.query, item.tags, item.kind) : null
  return <td className="p-2">{link && <Link to={link} className="underline">Search this</Link>}</td>
}
