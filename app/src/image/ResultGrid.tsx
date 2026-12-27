// Comparison grid: columns × rows. Columns always fit the window, without sideways scrolling; rows are virtual.
// Used by the Lab and the viewer's grid view; the caller supplies titles and cells.
import { memo, useMemo, type MouseEvent, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'
import { cx } from '../shared/format'
import { useSize } from '../shared/hooks'
import { VirtualList } from '../shared/VirtualList'
import { Thumbnail } from './Thumb'
import type { ImageItem } from './item'

export interface CellInfo {
  item?: ImageItem
  /** Being generated: the caller draws the content (preview) */
  running?: ReactNode
  /** Different settings, LoRA not loaded… */
  warning?: string
  /** Not known to be wrong, but not verified */
  uncertain?: string
  /** No image can be here (row without an original) */
  impossible?: boolean
  /** Eliminated column */
  dim?: boolean
}
export interface GridColumn { key: string; title: ReactNode; name: string }
/** min: smallest row height that fits the title */
export interface GridRow { key: string; title: ReactNode; name: string; min: number }

const GAP = 8

/** Side margins and scrollbar (image.css) */
const EDGE = 18 * 2 + 11

export const columnWidth = (box: number, rowTitle: number, count: number, max: number) =>
  Math.max(0, Math.floor(Math.min(max, (box - EDGE - rowTitle - GAP * count) / Math.max(1, count))))

const Cell = memo(function Cell({ info, width, size, selected, name, onOpen, onMenu }: {
  info: CellInfo; width: number; size: number; selected: boolean; name: string; onOpen: () => void; onMenu?: (e: MouseEvent, o: ImageItem) => void
}) {
  const { item, running, warning, uncertain, dim } = info
  const mark = warning ?? uncertain
  if (info.impossible) return <span />
  return (
    <button type="button" className={cx('cell', !item && !running && 'none', !!running && 'running', dim && 'dim', selected && 'selected')} style={{ width: width, height: size }} disabled={!item}
      aria-label={mark ? `${name}, ${mark}` : name} data-hint={mark} onClick={onOpen} onContextMenu={(e) => item && onMenu?.(e, item)}>
      {running ?? (item && <Thumbnail item={item} sidebar={Math.max(width, size)} />)}
      {mark && !running && <i className={cx('cell-warning', !warning && 'uncertain')}>{warning ? <AlertTriangle size={13} /> : '?'}</i>}
    </button>
  )
}, (a, b) => a.info === b.info && a.width === b.width && a.size === b.size && a.selected === b.selected && a.name === b.name)

export function ResultGrid({ columns, rows, cell, ratio, selected, onOpen, onMenu, rowWidth = 150, maxColumns = 330 }: {
  columns: GridColumn[]; rows: GridRow[]
  /** Must return the same object for the same cell, so only changed cells redraw */
  cell: (row: number, column: number) => CellInfo
  /** Width / height of the cell */
  ratio: (row: number, column: number) => number
  selected?: { row: number; column: number }
  onOpen: (row: number, column: number) => void
  onMenu?: (e: MouseEvent, o: ImageItem) => void
  rowWidth?: number; maxColumns?: number
}) {
  const [box, { w }] = useSize<HTMLDivElement>()
  const width = columnWidth(w, rowWidth, columns.length, maxColumns)
  const sizes = useMemo(() => width > 0 ? rows.map((s, i) => Math.max(s.min, ...columns.map((_c, j) => Math.round(width / ratio(i, j)))) + GAP) : [],
  // eslint-disable-next-line react-hooks/exhaustive-deps
    [rows, columns, width])
  const pattern = { gridTemplateColumns: `${rowWidth}px repeat(${columns.length},${width}px)`, columnGap: GAP }
  return (
    <div className="grid" ref={box}>
      <div className="grid-head" style={pattern}><span />{columns.map((s) => <div key={s.key}>{s.title}</div>)}</div>
      <VirtualList className="grid-body" sizes={sizes} show={selected?.row} draw={(i, top) => {
        const s = rows[i]
        return (
          <div key={s.key} className="grid-row" style={{ top: top, ...pattern }}>
            <div className="grid-row-head">{s.title}</div>
            {columns.map((c, j) => (
              <Cell key={c.key} info={cell(i, j)} width={width} size={Math.round(width / ratio(i, j))} selected={selected?.row === i && selected.column === j}
                name={`${c.name}, ${s.name}`} onOpen={() => onOpen(i, j)} onMenu={onMenu} />
            ))}
          </div>
        )
      }} />
    </div>
  )
}
