// Gallery calculations without components (unit tested).
import { language, t } from '../i18n'
import type { TilesRow } from '../image/ThumbGrid'

/** "": all; "0": today; "7", "30": last days; "2026-12": a month */
export type DateRange = string

export const PRESET_DATES: [DateRange, string][] = [['', t('Any date')], ['0', t('Today')], ['7', t('Last 7 days')], ['30', t('Last 30 days')]]

const seconds = (d: Date) => d.getTime() / 1000

/** The range the engine expects: after is inclusive, before is exclusive. */
export function dateRange(t: DateRange, now = new Date()): { after?: number; before?: number } {
  if (!t) return {}
  const month = /^(\d{4})-(\d{2})$/.exec(t)
  if (month) return { after: seconds(new Date(Number(month[1]), Number(month[2]) - 1, 1)), before: seconds(new Date(Number(month[1]), Number(month[2]), 1)) }
  // From the calendar instead of adding days, so daylight saving does not shift the date.
  return { after: seconds(new Date(now.getFullYear(), now.getMonth(), now.getDate() - Number(t))) }
}

export function dateName(t: DateRange): string {
  const ready = PRESET_DATES.find(([d]) => d === t)
  if (ready) return ready[1]
  const [year, month] = t.split('-').map(Number)
  return new Date(year, month - 1, 1).toLocaleDateString(language(), { month: 'long', year: 'numeric' })
}

/** The image one row up or down whose center is closest. */
export function verticalNeighbor(rows: readonly TilesRow[], i: number, direction: number): number | undefined {
  const s = rows.findIndex((x) => i >= x.first && i < x.first + x.ratios.length)
  const target = rows[s + direction]
  if (s < 0 || !target) return undefined
  const centers = ({ ratios, size }: TilesRow) => { let x = 0; return ratios.map((o) => { const middle = x + o * size / 2; x += o * size; return middle }) }
  const middle = centers(rows[s])[i - rows[s].first]
  const distance = centers(target).map((x) => Math.abs(x - middle))
  return target.first + distance.indexOf(Math.min(...distance))
}

const body = (name: string) => name.replace(/(FAV)?\.\w+$/, '')

/** The same image in a refreshed list: it may have been favorited or moved to another folder. If two images share the name, a moved one is not guessed. */
export function findImage<T extends { key: string; variant: string | number }>(items: readonly T[], key: string | undefined): T | undefined {
  if (!key) return undefined
  const same = items.find((o) => o.key === key) ?? items.find((o) => body(o.key) === body(key))
  if (same) return same
  const name = body(key.split('/').pop()!)
  const moved = items.filter((o) => body(o.key.split('/').pop()!) === name)
  return moved.length === 1 ? moved[0] : undefined
}

export const fileTitle = (image: string) => image.split('/').pop()!.replace(/\.\w+$/, '')
export const folder = (image: string) => image.split('/').slice(0, -1).join(' › ')
