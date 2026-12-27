// From the engine's grid to the one on screen: cell items, navigation and the fairness line. Pure functions.
import { queryText } from '../api/client'
import type { Cell, RowInfo, ColumnInfo, Grid } from '../api/types'
import { t, tn } from '../i18n'
import type { ImageItem } from '../image/item'

const DEFAULT = { w: 832, h: 1216 }
const UNVERIFIED = t('Could not verify that the LoRA was loaded')

export const cellKey = (column: string, row: string) => `${column}\n${row}`

export interface Tiles {
  grid: Grid
  cells: Map<string, Cell>
  items: Map<string, ImageItem>
  /** Row key → dataset image */
  originals: Map<string, ImageItem>
}

const size = (r: RowInfo, c?: ColumnInfo) => ({ width: r.width ?? c?.width ?? DEFAULT.w, height: r.height ?? c?.height ?? DEFAULT.h })
export const rowRatio = (r: RowInfo, c?: ColumnInfo) => { const b = size(r, c); return b.width / b.height }

const frameUrl = (r: { dataset: string; frame: string }) => (size?: number) => `/m/dataset/frame${queryText({ dataset: r.dataset, name: r.frame, size })}`
export const frameItem = (dataset: string, frame: string, size: { width: number; height: number }): ImageItem => ({
  key: `frame:${dataset}/${frame}`, image: '', variant: '', ...size, prompt: '', seed: null, variant_id: '', upscale: false, input: '', address: frameUrl({ dataset, frame }),
})

/** Unchanged cells keep their item from the previous grid, so only changed cells redraw. */
export function setupTiles(grid: Grid, previous?: Tiles): Tiles {
  const columns = new Map(grid.columns.map((c) => [c.key, c]))
  const rows = new Map(grid.rows.map((r) => [r.key, r]))
  const cells = new Map<string, Cell>()
  const items = new Map<string, ImageItem>()
  for (const h of grid.cells) {
    const k = cellKey(h.column, h.row)
    const r = rows.get(h.row)
    const c = columns.get(h.column)
    if (!r || !c) continue
    const oldCell = previous?.cells.get(k)
    cells.set(k, oldCell && JSON.stringify(oldCell) === JSON.stringify(h) ? oldCell : h)
    const old = previous?.items.get(k)
    items.set(k, old?.image === h.image && old.variant === h.time ? old : {
      key: k, image: h.image, variant: h.time, ...size(r, c), prompt: r.prompt, seed: h.seed, variant_id: String(c.definition.variant_id ?? ''), upscale: false, input: '',
    })
  }
  const originals = new Map(grid.rows.filter((r) => r.frame).map((r) => [r.key, previous?.originals.get(r.key) ?? frameItem(r.dataset, r.frame, size(r))]))
  return { grid, cells, items, originals }
}

/** What is wrong with the cell; empty when it is clean and verified. */
export function cellProblem(h: Cell): { warning?: string; uncertain?: string } {
  if (h.status !== 'clean') return { warning: h.reasons.join('; ') || t('Generated with different settings') }
  return h.lora === 'unverified' ? { uncertain: h.lora_message ? `${UNVERIFIED}. ${h.lora_message}` : UNVERIFIED } : {}
}

export interface Cleanup { text: string; warning: boolean; problems: { column: string; row: string; name: string; reason: string }[] }

/** Says "same seed, same settings, LoRA loaded" only when that is verified for every cell. */
export function cleanup(grid: Grid): Cleanup | undefined {
  const names = new Map([...grid.columns.map((c) => [c.key, c.label] as const), ...grid.rows.map((r) => [r.key, r.name] as const)])
  const eliminated = new Set(grid.columns.filter((c) => c.status === 'eliminated').map((c) => c.key))
  const counted = grid.cells.filter((h) => !eliminated.has(h.column))
  if (!counted.length) return undefined
  const problems = counted.flatMap((h) => {
    const { warning, uncertain } = cellProblem(h)
    const reason = warning ?? uncertain
    return reason ? [{ column: h.column, row: h.row, name: `${names.get(h.column)}, ${names.get(h.row)}`, reason }] : []
  })
  if (!problems.length) return { text: cleanText(grid, counted.some((h) => h.lora === 'verified')), warning: false, problems }
  const notLoaded = counted.filter((h) => h.status === 'faulty').length
  const different = counted.filter((h) => h.status === 'old').length
  const uncertain = problems.length - notLoaded - different
  const parts = [
    different && tn(different, '{n} cell has different settings', '{n} cells have different settings'), notLoaded && tn(notLoaded, 'LoRA not loaded in {n} cell', 'LoRA not loaded in {n} cells'),
    uncertain && tn(uncertain, 'LoRA not verified in {n} cell', 'LoRA not verified in {n} cells'),
  ].filter(Boolean)
  return { text: parts.join(', '), warning: true, problems }
}

export const cleanText = (grid: Pick<Grid, 'diffs'>, lora: boolean) =>
  grid.diffs.length
    ? lora ? t('Same seed, LoRA loaded, different: {list}', { list: grid.diffs.join(', ') }) : t('Same seed, different: {list}', { list: grid.diffs.join(', ') })
    : lora ? t('Same seed, same settings, LoRA loaded') : t('Same seed, same settings')

/** Arrow keys in focus mode skip cells without an image and, sideways, eliminated columns. */
export function neighborCell(g: Tiles, k: { row: number; column: number }, dRow: number, dColumn: number): { row: number; column: number } | undefined {
  const { columns, rows } = g.grid
  for (let r = k.row + dRow, c = k.column + dColumn; r >= 0 && c >= 0 && r < rows.length && c < columns.length; r += dRow, c += dColumn) {
    if (g.items.has(cellKey(columns[c].key, rows[r].key)) && (dRow || columns[c].status !== 'eliminated')) return { row: r, column: c }
  }
  return undefined
}
