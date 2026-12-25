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

  // meme page
  "meme.title": "Мем {id}",
  "meme.loadFailed": "Не удалось загрузить этот мем",
  "meme.loadFailedHint": "Возможно, его удалили или произошёл сбой соединения.",
  "meme.backToExplore": "К обзору",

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

  // home rails
  "rail.seeAll": "Смотреть все",
  "home.title": "Найдите подходящий мем на любой случай",
  "home.subtitle": "Ищите в библиотеке мемов по тексту на меме, по тому, что на нём изображено, или по настроению.",
  "home.searchLabel": "Поиск мемов",
  "home.submit": "Найти",
  "home.lastSearches": "Недавние запросы",
  "home.clear": "Очистить",
  "home.clearLabel": "Очистить историю запросов",
  "home.examples": "Примеры запросов",
  "home.try": "Например:",
  "home.replyTitle": "Ответьте мемом",
  "home.replyHint": "Вставьте сообщение, на которое хотите ответить, и получите подходящие мемы.",
  "home.replyOpen": "Открыть",
  "home.noMemes": "Мемов пока нет.",
  "home.nothingYet": "Здесь пока пусто, загляните позже.",
  "home.recent": "Недавно добавленные",
  "home.recentFailed": "Не удалось загрузить новые мемы.",
  "home.trending": "Популярное",
  "home.trendingHint": "Мемы, которые всплывают снова и снова.",

  // search and recommendations
  "search.placeholder": "Поиск мемов...",
  "recommendations.placeholder": "Фильтр рекомендаций...",

  // trending memes
  "trending.window": "Период",
  "trending.allTime": "За всё время",
  "trending.last30": "За 30 дней",
  "trending.loadFailed": "Не удалось загрузить популярные мемы.",
  "trending.retry": "Повторить",
  "trending.gain": "+{gain} за 30 дней",
  "trending.popularity": "Популярность {popularity}",
  "trending.empty": "Популярных мемов пока нет",
  "trending.empty30": "За последние 30 дней популярных мемов нет",
  "trending.emptyHint": "Мемы попадают сюда, когда объединяются их дубликаты: чем больше копий мема встречается, тем он популярнее.",
  "trending.browse": "Смотреть мемы",
  "trending.showMore": "Показать ещё",

  // reply page
  "reply.title": "Подобрать мем к сообщению",
  "reply.message.label": "Сообщение, на которое отвечаете",
  "reply.message.placeholder": "Вставьте сообщение, на которое хотите ответить мемом",
  "reply.message.hint": "Нажмите Ctrl+Enter, чтобы найти.",
  "reply.message.truncated": "Читаются только первые {limit} символов.",
  "reply.message.limitReached": "Достигнут предел в {limit} символов",
  "reply.message.submit": "Найти мем",

  // reply results
  "reply.results": "Результаты",
  "reply.found": { one: "Найден {count} мем", few: "Найдено {count} мема", many: "Найдено {count} мемов", other: "Найдено {count} мема" },
  "reply.shownMore": { one: "Показан {count} мем, есть ещё", few: "Показано {count} мема, есть ещё", many: "Показано {count} мемов, есть ещё", other: "Показано {count} мема, есть ещё" },
  "reply.empty": "Подходящих мемов нет",
  "reply.emptyHint": "Попробуйте снять фильтр выше.",
  "reply.loading": "Загрузка…",
  "reply.activeFilters": "Выбранные фильтры",
  "reply.removeFilter": "Снять фильтр ({axis}): {value}",

  // reply status
  "reply.status.reading": "Читаем ваше сообщение…",
  "reply.status.unavailable": "Поиск по сообщению здесь недоступен.",
  "reply.degraded.title": "Упрощённое понимание.",
  "reply.degraded.text": "Использован более простой подбор. Результаты могут быть менее точными.",
  "reply.degraded.textWithReasons": "Использован более простой подбор: {reasons}. Результаты могут быть менее точными.",
  "reply.reason.unavailable": "языковая модель недоступна",
  "reply.reason.timeout": "языковая модель отвечала слишком долго",
  "reply.reason.invalid_output": "языковая модель дала непригодный ответ",
  "reply.reason.breaker_open": "языковая модель временно отключена после повторных сбоев",
  "reply.reason.embed_unavailable": "модель сходства недоступна",
  "reply.reason.empty_input": "в сообщении нечего читать",
  "reply.error.validation": "Запрос отклонён. Проверьте сообщение и свои правки и попробуйте снова.",
  "reply.error.failed": "Во время поиска что-то пошло не так. Попробуйте ещё раз.",

  // reply reading, axes and value picker
  "reply.axis.emotion": "Эмоция",
  "reply.axis.stance": "Позиция",
  "reply.axis.topic": "Тема",
  "reply.axis.tone": "Тон",
  "reply.axis.situation": "Ситуация",
  "reply.axis.lexical": "Совпадение слов",
  "reply.reading.title": "Как я понял ваше сообщение",
  "reply.reading.language": "Язык: {language}",
  "reply.reading.edited": "Изменено",
  "reply.reading.reset": "Вернуть исходное прочтение",
  "reply.reading.unreadable": "Не удалось разобрать ваше сообщение. Опишите ситуацию ниже и добавьте значения сами, чтобы уточнить поиск.",
  "reply.messageLanguage.en": "английский",
  "reply.messageLanguage.ru": "русский",
  "reply.messageLanguage.es": "испанский",
  "reply.messageLanguage.other": "другой",
  "reply.chip.none": "нет",
  "reply.chip.remove": "Убрать ({axis}): {value}",
  "reply.picker.add": "+ Добавить",
  "reply.picker.axis": "({axis})",
  "reply.picker.listLabel": "Добавить: {axis}",
  "reply.picker.empty": "Больше значений нет",

  // reply result card, explanation, rating and forgetting the text
  "reply.card.similar": { one: "+{count} похожий", few: "+{count} похожих", many: "+{count} похожих", other: "+{count} похожих" },
  "reply.card.wordsOnly": "Найден только по словам",
  "reply.card.why": "Почему этот мем",
  "reply.why.neutral": "по этому признаку значения нет (нейтрально)",
  "reply.why.situation": "похожая ситуация",
  "reply.why.lexical": "в меме есть слова из вашего сообщения",
  "reply.why.noMatch": "совпадающих значений нет",
  "reply.why.close": "{meme} (близко к вашему: {query})",
  "reply.why.score": "совпадение",
  "reply.rating.label": "Оцените результат",
  "reply.rating.good": "Подходит",
  "reply.rating.acceptable": "Сойдёт",
  "reply.rating.bad": "Не подходит",
  "reply.rating.saved": "Сохранено: {grade}",
  "reply.rating.cleared": "Оценка снята",
  "reply.rating.failed": "Не удалось сохранить оценку",
  "reply.forget.button": "Удалить текст этого сообщения",
  "reply.forget.warning": "Сохранённый текст этого сообщения будет удалён, оценки останутся. При новой оценке текст сохранится снова.",
  "reply.forget.confirm": "Подтвердить",
  "reply.forget.cancel": "Отмена",
  "reply.forget.done": "Текст удалён",
  "reply.forget.failed": "Не удалось удалить текст",
}
