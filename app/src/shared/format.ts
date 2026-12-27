// Number, date and text formats, in the active language.
import { language, t } from '../i18n'

export const cx = (...a: (string | false | undefined | null)[]) => a.filter(Boolean).join(' ')

/** All three languages use a decimal point, so the text can be typed back into a field. */
export const number = (n: number, digits = 3) => n.toLocaleString(language(), { maximumFractionDigits: digits, useGrouping: false })
export const sizeText = (g: number | null | undefined, y: number | null | undefined) => g && y ? `${g}×${y}` : ''

/** Case, accents and full or half width do not affect search. Japanese voicing marks stay: they change the letter. */
export const simplify = (s: string) => s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').normalize('NFC').toLowerCase()

/** Every part must appear in at least one of the texts. */
export function matches(query: string, ...texts: string[]): boolean {
  const all = simplify(texts.join(' '))
  return simplify(query).split(/\s+/).every((p) => all.includes(p))
}

const DAY_MS = 86_400_000
const dayStart = (ms: number) => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime() }
/** Calendar days between a time in seconds (engine time) and now */
const dayCount = (seconds: number, now: number) => Math.max(0, Math.round((dayStart(now) - dayStart(seconds * 1000)) / DAY_MS))

/** "Today", "3 days ago", "20 min ago" */
function ago(n: number, unit: Intl.RelativeTimeFormatUnit): string {
  const text = new Intl.RelativeTimeFormat(language(), { numeric: 'auto', style: unit === 'minute' || unit === 'hour' ? 'short' : 'long' }).format(-n, unit).replace('.', '')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** seconds (engine time) → "Today", "3 days ago" */
export function daysAgo(seconds: number | null | undefined, now = Date.now()): string {
  if (!seconds) return ''
  const day = dayCount(seconds, now)
  if (day < 14) return ago(day, 'day')
  if (day < 60) return ago(Math.round(day / 7), 'week')
  if (day < 730) return ago(Math.round(day / 30), 'month')
  return ago(Math.round(day / 365), 'year')
}

/** Minutes and hours for the recent past, days for the rest. */
export function when(seconds: number | null | undefined, now = Date.now()): string {
  if (!seconds) return ''
  const minutes = Math.floor((now - seconds * 1000) / 60_000)
  if (minutes < 1) return t('Just now')
  if (minutes < 60) return ago(minutes, 'minute')
  if (minutes < 60 * 6) return ago(Math.floor(minutes / 60), 'hour')
  return daysAgo(seconds, now)
}

export function dateTime(seconds: number, now = Date.now()): string {
  const moment = new Date(seconds * 1000)
  const time: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' }
  const day = dayCount(seconds, now)
  if (day <= 1) return `${ago(day, 'day')} ${moment.toLocaleTimeString(language(), time)}`
  const year = moment.getFullYear() === new Date(now).getFullYear() ? undefined : 'numeric'
  return moment.toLocaleString(language(), { day: 'numeric', month: 'long', year, ...time })
}

const unitText = (n: number, unit: 'second' | 'minute' | 'hour') => n.toLocaleString(language(), { style: 'unit', unit, unitDisplay: 'short' })

export function durationText(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return ''
  if (seconds < 60) return unitText(Math.max(1, Math.round(seconds)), 'second')
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return unitText(minutes, 'minute')
  return [unitText(Math.floor(minutes / 60), 'hour'), minutes % 60 ? unitText(minutes % 60, 'minute') : ''].filter(Boolean).join(' ')
}

/** "Series\\Sub\\name.safetensors" → { name: "name", folder: "Series › Sub" } */
export function fileName(path: string): { name: string; folder: string } {
  const parts = path.split(/[\\/]/)
  const last = parts.pop() ?? path
  return { name: last.replace(/\.(safetensors|ckpt|pt|pth|gguf|sft)$/i, ''), folder: parts.join(' › ') }
}
