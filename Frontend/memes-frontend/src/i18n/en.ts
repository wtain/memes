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
} satisfies Record<string, string | { one: string; other: string }>
