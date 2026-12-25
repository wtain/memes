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

  // shared states
  "common.loadingMore": "Загрузка...",

  // meme card
  "card.imageAlt": "Мем",
  "card.closeHint": "(нажмите, чтобы закрыть)",
  "card.cluster": "Кластер {id}",
  "card.copyId": "Скопировать идентификатор картинки",
  "card.copied": "Скопировано",

  // meme actions
  "actions.label": "Действия с мемом",
  "actions.copyImage": "Копировать картинку",
  "actions.download": "Скачать",
  "actions.copyLink": "Копировать ссылку",
  "actions.share": "Поделиться",
  "actions.openImage": "Открыть картинку",
  "actions.imageCopied": "Картинка скопирована",
  "actions.linkCopied": "Ссылка скопирована",
  "actions.noImageCopy": "Для копирования картинки нужен HTTPS или браузер поновее. Вместо неё скопирована ссылка.",
  "actions.animatedGif": "Анимированный GIF нельзя скопировать как картинку. Скопирована ссылка; чтобы сохранить анимацию, скачайте файл или поделитесь им.",
  "actions.animatedGifFailed": "Анимированные GIF нельзя скопировать как картинку. Скачайте файл или скопируйте ссылку.",
  "actions.blocked": "Браузер запретил копирование. Попробуйте ещё раз или скачайте файл.",
  "actions.network": "Не удалось загрузить картинку для копирования.",
  "actions.convert": "Не удалось преобразовать картинку. Скачайте файл.",
  "actions.tooLarge": "Слишком большая картинка для копирования. Скачайте файл.",
  "actions.unsupported": "Не удалось скопировать. Скачайте файл или скопируйте ссылку из адресной строки.",
  "actions.downloadStarted": "Скачивание началось",
  "actions.downloadFallback": "Не удалось скачать напрямую, открываем картинку в новой вкладке. Если ничего не открылось, разрешите всплывающие окна.",
  "actions.shareFailed": "Не удалось поделиться.",

  // pop-ups and toasts
  "modal.details": "Подробности",
  "modal.close": "Закрыть",
  "toast.dismiss": "Скрыть",
  "details.modalTitle": "О меме",
  "details.previous": "Предыдущий мем",
  "details.next": "Следующий мем",

  // meme details
  "details.tabsLabel": "Информация о меме",
  "details.tabInfo": "Сведения",
  "details.tabSimilar": "Похожие",
  "details.tabStats": "Статистика",
  "details.id": "Идентификатор:",
  "details.fileName": "Имя файла: ",
  "details.textLines": "Строки текста:",
  "details.descriptions": "Описания:",
  "details.noDescription": "Описания пока нет",
  "details.tags": "Теги:",
  "details.prompt.general_description": "Общее описание",
  "details.visual": "По картинке",
  "details.semantic": "По смыслу",
  "details.noSemantic": "Для этой картинки пока нет сходства по смыслу",
  "details.noSimilar": "Похожих картинок не найдено",
  "details.conceptId": "Номер",
  "details.conceptName": "Название",

  // tags
  "tags.showLess": "свернуть",
  "tags.more": "+{n} ещё",

  // meme figures
  "popularity.title": "Популярность",
  "popularity.status.flagged": "помечен",
  "popularity.status.discarded": "объединён с другим",
  "popularity.source.own": "Сама картинка",
  "popularity.source.hash_in_batch": "Одинаковые файлы, добавленные вместе",
  "popularity.source.hash_cross_corpus": "Одинаковые файлы, добавленные повторно",
  "popularity.source.ingest_tier_a": "Проверка при загрузке, близкое совпадение",
  "popularity.source.ingest_tier_b": "Проверка при загрузке, неточное совпадение",
  "popularity.source.cluster_review": "Страница дубликатов",
  "popularity.source.agent_review": "Команда проверки дубликатов",
  "popularity.source.file_duplicates": "Одинаковые файлы, найденные в коллекции",
  "popularity.source.adjustment": "Ручная корректировка",
  "popularity.source.comics_build": "Сборка комикса",
  "saves.title": "Сохранения",
  "saves.lastSaved": "последнее сохранение {date}",
  "impressions.title": "Показы",
  "impressions.window": { one: "({shown} за последний {count} день)", few: "({shown} за последние {count} дня)", many: "({shown} за последние {count} дней)", other: "({shown} за последние {count} дня)" },
  "impressions.lastShown": "последний показ {date}",

  // lists
  "list.loadFailed": "Не удалось загрузить мемы",
  "list.noMatch": "Подходящих мемов нет",
  "list.noMatchHint": "Попробуйте меньше слов или снимите фильтр.",
  "list.empty": "Здесь пока пусто",

  // filters
  "filters.title": "Фильтры",
  "filters.clear": "Сбросить фильтры",
  "filters.close": "Закрыть фильтры",
  "filters.none": "(не выбрано)",
  "filters.many": "(несколько)",
  "filters.clearSelection": "Очистить выбор",
  "filters.placeholder": "Фильтр...",
  "filters.noResults": "Ничего не найдено",

  // "I didn't find it"
  "notFound.button": "Нужного здесь нет",
  "notFound.noted": "Записали",
  "notFound.failed": "Не удалось отправить, попробуйте ещё раз",
}
