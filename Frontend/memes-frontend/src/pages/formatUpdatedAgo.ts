import type { TextKey, TextParams } from '../i18n/translate'

export function formatUpdatedAgo(
  computedAt: string | null | undefined,
  t: (key: TextKey, params?: TextParams) => string,
  now: number = Date.now(),
): string | null {
  if (!computedAt) return null
  const then = Date.parse(computedAt)
  if (Number.isNaN(then)) return null

  const minutes = Math.floor((now - then) / 60_000)
  if (minutes < 1) return t('stats.updatedNow')
  if (minutes < 60) return t('stats.updatedMinutes', { n: minutes })
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return t('stats.updatedHours', { n: hours })
  return t('stats.updatedDays', { n: Math.floor(hours / 24) })
}
