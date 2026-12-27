// Focus mode: the image fills the window. Columns are epochs or settings, rows are prompts and seeds.
import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Check } from 'lucide-react'
import { t } from '../i18n'
import { Viewer, type Location } from '../image/Viewer'
import { cx } from '../shared/format'
import { LinkButton } from '../shared/Controls'
import { openMenu } from '../shared/Layer'
import { changeMark, setMark, MARK_NAME, findGrid, useLab, type FocusRequest } from './state'
import { cellKey, cellProblem, neighborCell, cleanText } from './view'
import { cellMenu, refreshCell } from './menus'
import { GridField, useTiles } from './GridField'

function NoteField({ label, note, save, close }: { label: string; note: string; save: (t: string) => void; close: () => void }) {
  const [text, setText] = useState(note)
  const finish = () => { if (text !== note) save(text); close() }
  return (
    <input autoFocus className="field focus-note" aria-label={t('Note')} placeholder={t('Note for {name}', { name: label })} value={text} onChange={(e) => setText(e.target.value)} onBlur={finish}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(); document.querySelector<HTMLElement>('.viewer')?.focus() } }} />
  )
}

export function Focus({ request }: { request: Extract<FocusRequest, { kind: 'review' }> }) {
  const grid = useLab((s) => findGrid(s, request.grid))
  const g = useTiles(grid)
  const [place, setPlace] = useState<{ row: string; column: string }>()
  const [noteOpen, setNoteOpen] = useState(false)
  const close = () => useLab.setState({ focus: undefined })
  // Without a given cell, start at the first one that has an image and is not eliminated.
  const first = useMemo(() => {
    if (!g) return undefined
    const { columns, rows } = g.grid
    for (const r of request.row ? rows.filter((x) => x.key === request.row) : rows) {
      for (const c of request.column ? columns.filter((x) => x.key === request.column) : columns.filter((x) => x.status !== 'eliminated')) {
        if (g.items.has(cellKey(c.key, r.key))) return { row: r.key, column: c.key }
      }
    }
    return undefined
  }, [g, request])
  // Pin the first place found, so eliminating the open column does not jump to another one.
  if (!place && first) setPlace(first)
  const current = place ?? first
  const location: Location = { row: g?.grid.rows.findIndex((r) => r.key === current?.row) ?? -1, column: g?.grid.columns.findIndex((c) => c.key === current?.column) ?? -1 }
  const c = g?.grid.columns[location.column]
  const r = g?.grid.rows[location.row]
  // The current row or column may have been removed from the grid.
  const empty = !c || !r
  useEffect(() => { if (grid && empty) close() }, [grid, empty])
  if (!g || !current || !c || !r) return null

  const { columns, rows } = g.grid
  const take = (k: Location) => columns[k.column] && rows[k.row] ? g.items.get(cellKey(columns[k.column].key, rows[k.row].key)) : undefined
  const h = g.cells.get(cellKey(c.key, r.key))
  const original = g.originals.get(r.key)
  const problem = h && cellProblem(h)
  const reason = problem?.warning ?? problem?.uncertain
  const mark = (status: 'finalist' | 'eliminated') => changeMark(g.grid.id, c.key, status)
  return (
    <Viewer location={location} take={take} neighbor={(k, dr, dc) => neighborCell(g, k, dr, dc)} onClose={close} fullScreen={request.fullScreen} keepOpen={noteOpen} firstView={request.original && original ? 'two' : request.view}
      onLocation={(k) => { setNoteOpen(false); setPlace({ row: rows[k.row].key, column: columns[k.column].key }) }}
      name={(k) => columns[k.column]?.label ?? ''} rowName={(k) => t('{name}, seed {seed}', { name: rows[k.row].name, seed: rows[k.row].seed })}
      original={original && { item: original, name: t('Original') }} noOriginal={g.originals.size ? t('This row has no original image') : undefined}
      onMenu={(e, o) => h && openMenu(e, cellMenu(g.grid.id, h, o, close))}
      extraKeys={[{ shortcut: 'f', name: t('Finalist'), run: () => mark('finalist') }, { shortcut: 'x', name: t('Eliminate'), run: () => mark('eliminated') }, { shortcut: 'n', name: t('Note'), run: () => { if (!c.reference) setNoteOpen(true) } }]}
      grid={(single) => (
        <GridField g={g} dark selected={current} onOpen={(row, column) => { setPlace({ row, column: column || current.column }); single() }} />
      )}
      title={(
        <>
          <b title={c.detail}>{c.label}</b><span>{t('{name}, seed {seed}', { name: r.name, seed: r.seed })}</span>
          {c.status !== 'candidate' && <span className={cx('focus-mark', c.status)}>{MARK_NAME[c.status]}</span>}
          {noteOpen ? <NoteField key={c.key} label={c.label} note={c.note} save={(note) => void setMark(g.grid.id, c.key, { note })} close={() => setNoteOpen(false)} />
            : c.note && <span className="focus-note-text">{c.note}</span>}
        </>
      )}
      right={h && (reason
        ? <span className="cleanup warning" title={reason}><AlertTriangle size={14} /><span className="shorten">{reason}</span><LinkButton onClick={() => void refreshCell(g.grid.id, [h])}>{t('Generate again')}</LinkButton></span>
        : <span className="cleanup"><Check size={14} strokeWidth={2.5} />{cleanText(g.grid, h.lora === 'verified')}</span>)} />
  )
}
