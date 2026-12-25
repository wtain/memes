/**
 * The source catalog: dotted keys grouped by screen, `{name}` placeholders. A plural entry is picked
 * by `params.count`. Every key added here must also be added to ru.ts.
 */
export const en = {
  // common
  "common.memeCount": { one: "{count} meme", other: "{count} memes" },
  "common.loading": "Loading",
  "common.tryAgain": "Try again",

  // language switch
  "language.label": "Language",

  // header
  "nav.label": "Main",
  "nav.home": "Home",
  "nav.find": "Find",
  "nav.library": "Library",
  "nav.search": "Search",
  "nav.reply": "Reply",
  "nav.recommendations": "Recommendations",
  "nav.explore": "Explore",
  "nav.trends": "Trends",
  "nav.trendingMemes": "Trending memes",
  "nav.concepts": "Concepts",
  "nav.statistics": "Statistics",

  // account menu
  "account.label": "Account",
  "account.signIn": "Sign in",
  "account.signOut": "Sign out",
  "role.anonymous": "Visitor",
  "role.user": "User",
  "role.contributor": "Contributor",
  "role.admin": "Admin",

  // sign-in and unreachable screens
  "signin.title": "Sign in",
  "signin.invitation": "Access is by invitation.",
  "signin.notInvited": "This account is not invited.",
  "signin.failed": "Sign-in failed. Try again.",
  "signin.google": "Sign in with Google",
  "unreachable.message": "Can't reach the server.",

  // concepts
  "concepts.modalTitle": "Concept: {name}",

  // shared states
  "common.loadingMore": "Loading...",

  // meme card
  "card.imageAlt": "Meme",
  "card.closeHint": "(click to close)",
  "card.cluster": "Cluster {id}",
  "card.copyId": "Copy image ID",
  "card.copied": "Copied",

  // meme actions
  "actions.label": "Share actions",
  "actions.copyImage": "Copy image",
  "actions.download": "Download",
  "actions.copyLink": "Copy link",
  "actions.share": "Share",
  "actions.openImage": "Open image",
  "actions.imageCopied": "Image copied",
  "actions.linkCopied": "Link copied",
  "actions.noImageCopy": "Image copy needs HTTPS or a newer browser. Link copied instead.",
  "actions.animatedGif": "Animated GIF cannot be copied as an image. Image link copied; use Download or Share to keep the animation.",
  "actions.animatedGifFailed": "Animated GIFs cannot be copied as an image. Use Download or Copy link.",
  "actions.blocked": "Copy was blocked by the browser. Try again or use Download.",
  "actions.network": "Could not load the image to copy.",
  "actions.convert": "Could not convert the image. Use Download.",
  "actions.tooLarge": "Too large to copy. Use Download.",
  "actions.unsupported": "Could not copy. Use Download, or copy the link from the address bar.",
  "actions.downloadStarted": "Download started",
  "actions.downloadFallback": "Could not download directly; opening the image in a new tab. If nothing opens, allow pop-ups.",
  "actions.shareFailed": "Could not share.",

  // pop-ups and toasts
  "modal.details": "Details",
  "modal.close": "Close",
  "toast.dismiss": "Dismiss",
  "details.modalTitle": "Meme Details",
  "details.previous": "Previous meme",
  "details.next": "Next meme",

  // meme details
  "details.tabsLabel": "Meme information",
  "details.tabInfo": "Info",
  "details.tabSimilar": "Similar",
  "details.tabStats": "Stats",
  "details.id": "ID:",
  "details.fileName": "File name: ",
  "details.textLines": "Text Lines:",
  "details.descriptions": "Descriptions:",
  "details.noDescription": "No description available",
  "details.tags": "Tags:",
  "details.prompt.general_description": "General description",
  "details.visual": "Visual",
  "details.semantic": "Semantic",
  "details.noSemantic": "No semantic similarity available for this image yet",
  "details.noSimilar": "No similar images found",
  "details.conceptId": "ID",
  "details.conceptName": "Name",

  // tags
  "tags.showLess": "show less",
  "tags.more": "+{n} more",

  // meme figures
  "popularity.title": "Popularity",
  "popularity.status.flagged": "flagged",
  "popularity.status.discarded": "discarded",
  "popularity.source.own": "The image itself",
  "popularity.source.hash_in_batch": "Identical files dropped together",
  "popularity.source.hash_cross_corpus": "Identical files dropped again",
  "popularity.source.ingest_tier_a": "Ingestion review, close match",
  "popularity.source.ingest_tier_b": "Ingestion review, looser match",
  "popularity.source.cluster_review": "Duplicates page",
  "popularity.source.agent_review": "Duplicate review command",
  "popularity.source.file_duplicates": "Identical files found in the collection",
  "popularity.source.adjustment": "Manual adjustment",
  "popularity.source.comics_build": "Comics built",
  "saves.title": "Saves",
  "saves.lastSaved": "last saved {date}",
  "impressions.title": "Shown",
  "impressions.window": { one: "({shown} in the last {count} days)", other: "({shown} in the last {count} days)" },
  "impressions.lastShown": "last shown {date}",

  // lists
  "list.loadFailed": "Could not load memes",
  "list.noMatch": "No memes match",
  "list.noMatchHint": "Try fewer words or clear a filter.",
  "list.empty": "Nothing to show",

  // filters
  "filters.title": "Filters",
  "filters.clear": "Clear filters",
  "filters.close": "Close filters",
  "filters.none": "(none)",
  "filters.many": "(many)",
  "filters.clearSelection": "Clear selection",
  "filters.placeholder": "Filter...",
  "filters.noResults": "No results",

  // "I didn't find it"
  "notFound.button": "I didn't find it",
  "notFound.noted": "Noted",
  "notFound.failed": "Couldn't send, try again",
} satisfies Record<string, string | { one: string; other: string }>
