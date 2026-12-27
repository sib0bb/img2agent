// Columns of the character grid: base columns (a variant or a LoRA file) and the style LoRAs added on top.
// The engine stores a flat column list; this model is built from it and converted back.
import type { Variant, Column, Sweep } from '../api/types'
import { t } from '../i18n'
import { PRESET_SIZES } from '../shared/resolution'

export interface BaseColumn { key: string; variant_id?: string; file?: string; strength?: number | null; identity?: string | null }
export interface Artstyle { name: string; strength: number | null; targets: string[] }
export interface ColumnModel {
  bases: BaseColumn[]
  styles: Artstyle[]
  /** Also keep the column without the style LoRA */
  unstyled: boolean
}

export const baseKey = (s: Pick<Column, 'variant_id' | 'file'>) => s.variant_id ? `s:${s.variant_id}` : `l:${s.file}`

export function convertModel(columns: Column[]): ColumnModel {
  const bases = new Map<string, BaseColumn>()
  const styles = new Map<string, Artstyle>()
  const bare = new Set<string>()
  const styled = new Set<string>()
  for (const s of columns) {
    const key = baseKey(s)
    if (!bases.has(key)) bases.set(key, s.variant_id ? { key, variant_id: s.variant_id } : { key, file: s.file, strength: s.strength, identity: s.identity })
    const style = s.overrides?.lora_add?.[0]
    if (!style) { bare.add(key); continue }
    styled.add(key)
    const a = styles.get(style.name) ?? { name: style.name, strength: style.strength ?? null, targets: [] }
    a.targets.push(key)
    styles.set(style.name, a)
  }
  return { bases: [...bases.values()], styles: [...styles.values()], unstyled: !styled.size || [...styled].some((a) => bare.has(a)) }
}

export function convertToColumns({ bases, styles, unstyled }: ColumnModel): Column[] {
  return bases.flatMap(({ key, ...t }) => {
    const base: Column = t.variant_id ? { kind: 'variant', variant_id: t.variant_id } : { kind: 'lora', file: t.file, strength: t.strength, identity: t.identity }
    const own = styles.filter((s) => s.targets.includes(key))
    return [...(unstyled || !own.length ? [base] : []), ...own.map((s): Column => ({ ...base, overrides: { lora_add: [{ name: s.name, strength: s.strength }] } }))]
  })
}

// --- Setting sweep ---

export type SweepSetting = Sweep['setting']
export const SWEEP_SETTINGS: [SweepSetting, string][] = [
  ['lora', t('LoRA strength')], ['cfg', 'CFG'], ['steps', t('Steps')], ['model', t('Model')], ['sampler', t('Sampler')], ['scheduler', t('Scheduler')], ['resolution', t('Size')],
]
export const NUMERIC: SweepSetting[] = ['lora', 'cfg', 'steps']
const LIMIT: Partial<Record<SweepSetting, [number, number]>> = { lora: [0, 2], cfg: [0, 30], steps: [1, 150] }
const sizeValue = (w: number | null, h: number | null) => `${w}x${h}`

/** Starting values, including the character's current one. */
export function startValues(setting: SweepSetting, variant: Variant | undefined, options: string[]): string[] {
  const sdxl = variant?.family === 'sdxl'
  const combine = (now: string | null | undefined, other: string[]) => [...new Set([...(now ? [now] : []), ...other])].slice(0, 2)
  switch (setting) {
    case 'lora': return ['0.7', '0.85', '1', '1.15']
    case 'cfg': return sdxl ? ['3.5', '5', '6.5'] : ['1', '1.5', '2', '3']
    case 'steps': return sdxl ? ['20', '25', '30'] : ['8', '10', '14', '20']
    case 'model': return combine(variant?.model, options)
    case 'sampler': return combine(variant?.sampler, options)
    case 'scheduler': return combine(variant?.scheduler, options)
    case 'resolution': return combine(variant && sizeValue(variant.width, variant.height), PRESET_SIZES.map((b) => sizeValue(b.w, b.h)))
  }
}

/** Typed value in the engine's format; undefined when invalid. */
export function readValue(setting: SweepSetting, text: string): string | undefined {
  const t = text.trim().replace(',', '.')
  if (setting === 'resolution') {
    const m = /^(\d+)\s*[x×*]\s*(\d+)$/i.exec(t)
    const [w, h] = m ? [Number(m[1]), Number(m[2])].map((v) => Math.round(v / 8) * 8) : [0, 0]
    return w >= 256 && h >= 256 && w <= 4096 && h <= 4096 ? sizeValue(w, h) : undefined
  }
  const v = Number(t)
  const [min, max] = LIMIT[setting] ?? [0, 0]
  if (!t || Number.isNaN(v) || v < min || v > max) return undefined
  return String(setting === 'steps' ? Math.round(v) : v)
}

export const sortValues = (setting: SweepSetting, values: string[]) =>
  NUMERIC.includes(setting) ? [...new Set(values)].sort((a, b) => Number(a) - Number(b)) : [...new Set(values)]
