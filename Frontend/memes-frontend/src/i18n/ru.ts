import type { en } from "./en"

/** `other` is what Intl picks for fractions. */
type RuPlural = { one: string; few: string; many: string; other: string }

/** The same keys as en.ts, plural where it is plural: a missing or extra key or form fails `tsc -b`. */
export type RuCatalog = {
  [K in keyof typeof en]: (typeof en)[K] extends string ? string : RuPlural
}

export const ru: RuCatalog = {
  // common
  "common.memeCount": { one: "{count} мем", few: "{count} мема", many: "{count} мемов", other: "{count} мема" },
  "common.loading": "Загрузка",
  "common.tryAgain": "Попробовать снова",

  // language switch
  "language.label": "Язык",

  // header
  "nav.label": "Основное меню",
  "nav.home": "Главная",
  "nav.find": "Найти",
  "nav.library": "Библиотека",
  "nav.search": "Поиск",
  "nav.reply": "Ответ мемом",
  "nav.recommendations": "Рекомендации",
  "nav.explore": "Обзор",
  "nav.trends": "Тренды",
  "nav.trendingMemes": "Популярные мемы",
  "nav.concepts": "Концепты",
  "nav.statistics": "Статистика",

  // account menu
  "account.label": "Аккаунт",
  "account.signIn": "Войти",
  "account.signOut": "Выйти",
  "role.anonymous": "Гость",
  "role.user": "Пользователь",
  "role.contributor": "Участник",
  "role.admin": "Администратор",

  // sign-in and unreachable screens
  "signin.title": "Вход",
  "signin.invitation": "Доступ только по приглашению.",
  "signin.notInvited": "Этот аккаунт не приглашён.",
  "signin.failed": "Не удалось войти. Попробуйте ещё раз.",
  "signin.google": "Войти через Google",
  "unreachable.message": "Не удаётся связаться с сервером.",

  // concepts
  "concepts.modalTitle": "Концепт: {name}",
}
