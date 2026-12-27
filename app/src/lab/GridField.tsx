// Every grid in the Lab: characters, setting sweep, epoch test and the grid view in focus mode.
import { useEffect, useMemo, useRef, type MouseEvent } from 'react'
import { Flag, X } from 'lucide-react'
import type { RowInfo, ColumnInfo, Grid } from '../api/types'
import { requestPreview, useProgress } from '../state/progress'
import { useJobs } from '../state/jobs'
import { t } from '../i18n'
import { itemFromJob, type ImageItem } from '../image/item'
import { ResultGrid, type CellInfo } from '../image/ResultGrid'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { openMenu } from '../shared/Layer'
import { MARK_NAME, changeMark, useLab } from './state'
import { cellKey, cellProblem, setupTiles, rowRatio, type Tiles } from './view'
import { cellMenu, columnMenu } from './menus'
import { GROUPS } from './Scores'

export function useTiles(grid: Grid | undefined): Tiles | undefined {
  const previous = useRef<Tiles>(undefined)
  return useMemo(() => previous.current = grid && setupTiles(grid, previous.current?.grid.id === grid.id ? previous.current : undefined), [grid])
}

/** Preview of the running cell; only this redraws on each step. */
function LiveCell({ job_id, no }: { job_id: string; no: number }) {
  const frame = useProgress((s) => s.frame?.job_id === job_id && s.frame.no === no ? s.frame.address : undefined)
  return frame ? <img src={frame} alt="" draggable={false} data-live="frame" /> : <span className="scene-pending" />
}

/** The running cell and the ones just finished, so a cell does not look empty until the grid is read again. */
function useRunning(id: string): { running?: { job_id: string; no: number; cell: string }; completed: Map<string, ImageItem> } {
  const detail = useJobs((s) => s.queue.running?.grid === id ? s.details[s.queue.running.id] : undefined)
  return useMemo(() => {
    const o = detail?.items.find((x) => x.status === 'running')
    return {
      running: detail && o?.cell ? { job_id: detail.id, no: o.no, cell: cellKey(o.cell[0], o.cell[1]) } : undefined,
      completed: new Map(detail?.items.flatMap((x) => x.cell && x.image ? [[cellKey(x.cell[0], x.cell[1]), itemFromJob(detail, x)] as const] : [])),
    }
  }, [detail])
}

function ColumnTitle({ id, c, dark }: { id: string; c: ColumnInfo; dark?: boolean }) {
  const mark = MARK_NAME[c.status]
  return (
    <div className={cx('column-head', c.status)} onContextMenu={dark ? undefined : (e) => openMenu(e, columnMenu(id, c))}>
      <span title={[c.label, c.detail, c.error, c.note].filter(Boolean).join('\n')}>
        <b>{c.label.replace(/^\+ /, '+\u00a0')}</b><small className={cx(c.error && 'warning-text')}>{c.error || mark || c.detail}</small>{c.note && !dark && <small className="column-note">{c.note}</small>}
      </span>
      {!dark && !c.reference && (
        <div className="column-buttons">
          <Button icon={Flag} fullIcon={c.status === 'finalist'} active={c.status === 'finalist'} hint={c.status === 'finalist' ? t('Remove the finalist mark') : t('Mark as finalist')} name={t('{name}: finalist', { name: c.label })} onClick={() => changeMark(id, c.key, 'finalist')} />
          <Button icon={X} active={c.status === 'eliminated'} hint={c.status === 'eliminated' ? t('Undo') : t('Eliminate')} name={t('{name}: eliminate', { name: c.label })} onClick={() => changeMark(id, c.key, 'eliminated')} />
        </div>
      )}
    </div>
  )
}

const RowTitle = ({ r, previous }: { r: RowInfo; previous?: RowInfo }) => (
  <div className="row-head" title={r.prompt}>{r.set && r.set !== previous?.set && <em>{GROUPS.find(([k]) => k === r.set)?.[1]}</em>}<b>{r.name}</b><p>{r.prompt}</p><small>{t('Seed {seed}', { seed: r.seed })}</small></div>
)

const ORIGINAL = 'original'
type Axis = { key: string; name: string; column?: ColumnInfo; row?: RowInfo }

export function GridField({ g, dark, selected, flipped, onOpen }: {
  g: Tiles; dark?: boolean; selected?: { row: string; column: string }; flipped?: boolean
  /** empty column: the original image */
  onOpen: (row: string, column: string) => void
}) {
  const id = g.grid.id
  const eliminatedColumns = useLab((s) => s.eliminatedColumns)
  const { running, completed } = useRunning(id)
  useEffect(() => { requestPreview('lab', true); return () => requestPreview('lab', false) }, [])
  const { horizontal, vertical } = useMemo(() => {
    const columns: Axis[] = g.grid.columns.filter((c) => eliminatedColumns || c.status !== 'eliminated').map((c) => ({ key: c.key, name: c.label, column: c }))
    if (g.originals.size) columns.unshift({ key: ORIGINAL, name: t('Original') })
    const rows: Axis[] = g.grid.rows.map((r) => ({ key: r.key, name: t('{name}, seed {seed}', { name: r.name, seed: r.seed }), row: r }))
    return flipped ? { horizontal: rows, vertical: columns } : { horizontal: columns, vertical: rows }
  }, [g, eliminatedColumns, flipped])
  const title = (e: Axis, i: number, l: Axis[]) => e.row ? <RowTitle r={e.row} previous={l[i - 1]?.row} />
    : e.column ? <ColumnTitle id={id} c={e.column} dark={dark} /> : <div className="column-head"><span><b>{t('Original')}</b><small>{t('Dataset image')}</small></span></div>
  const pair = (i: number, j: number) => flipped ? { column: vertical[i], row: horizontal[j].row! } : { column: horizontal[j], row: vertical[i].row! }

  const cache = useRef(new Map<string, { signature: unknown[]; info: CellInfo }>())
  function cell(i: number, j: number): CellInfo {
    const { column, row } = pair(i, j)
    const k = cellKey(column.key, row.key)
    const h = g.cells.get(k)
    const item = column.column ? g.items.get(k) ?? completed.get(k) : g.originals.get(row.key)
    const thisRunning = running?.cell === k ? running : undefined
    const signature = [item, h, column.column?.status === 'eliminated', thisRunning?.no]
    const old = cache.current.get(k)
    if (old && old.signature.every((x, n) => x === signature[n])) return old.info
    const info: CellInfo = { item, ...(h ? cellProblem(h) : {}), impossible: !column.column && !item, dim: column.column?.status === 'eliminated', running: thisRunning && <LiveCell job_id={thisRunning.job_id} no={thisRunning.no} /> }
    cache.current.set(k, { signature, info })
    return info
  }
  const place = selected && { a: vertical.findIndex((e) => e.key === (flipped ? selected.column : selected.row)), b: horizontal.findIndex((e) => e.key === (flipped ? selected.row : selected.column)) }
  return (
    <ResultGrid rowWidth={dark ? 128 : 150} maxColumns={dark ? 480 : 330} selected={place && { row: place.a, column: place.b }}
      columns={horizontal.map((e, i) => ({ key: e.key, name: e.name, title: title(e, i, horizontal) }))} rows={vertical.map((e, i, l) => ({ key: e.key, name: e.name, title: title(e, i, vertical), min: !e.row ? 72 : e.row.set && e.row.set !== l[i - 1]?.row?.set ? 142 : 116 }))}
      cell={cell} ratio={(i, j) => { const { column, row } = pair(i, j); return rowRatio(row, column.column ?? g.grid.columns[0]) }}
      onOpen={(i, j) => { const { column, row } = pair(i, j); onOpen(row.key, column.column ? column.key : '') }}
      onMenu={dark ? undefined : (e: MouseEvent, o) => { const h = g.cells.get(o.key); if (h) openMenu(e, cellMenu(id, h, o)) }} />
  )
}
