// Lab: epoch test, character comparison and setting sweep. All three share the same grid and focus mode.
import { useEffect, useState } from 'react'
import { Eye, EyeOff, Flag, Image, Maximize2, MoreHorizontal, Table2, Undo2 } from 'lucide-react'
import { api } from '../api/client'
import { listenEvent } from '../state/connect'
import { notify, attempt } from '../state/notification'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { isWriting } from '../shell/shortcuts'
import { guessFromName } from '../characters/NewCharacter'
import { fileName, durationText } from '../shared/format'
import { Button, Segmented } from '../shared/Controls'
import { layerOpen, openMenu, Window } from '../shared/Layer'
import { EMPTY_GRID, setMark, labEvent, projectGrid, findGrid, readGridList, readGrid, writeGrid, useLab, type Mode, type GridMode } from './state'
import { EpochTest, openFocus, GenerateButton } from './EpochTest'
import { Blind } from './Blind'
import { columnActions, applyColumn, useColumnWindow } from './menus'
import { Focus } from './Focus'
import { GridField, useTiles } from './GridField'
import { firstPrompts, GridSetup } from './GridSetup'
import { CleanupRow } from './Cleanup'

const MODES: { value: Mode; name: string }[] = [{ value: 'epoch', name: t('Epoch test') }, { value: 'character', name: t('Characters') }, { value: 'setting', name: t('Setting sweep') }]

export function ModeSelection() {
  const mode = useLab((s) => s.mode)
  return <Segmented label={t('Type of comparison')} value={mode} onChange={(k) => useLab.setState({ mode: k })} options={MODES} />
}

const currentGridId = (s: ReturnType<typeof useLab.getState>) => s.mode === 'epoch' ? s.training && projectGrid(s.training) : s.currentGrid[s.mode]

/** Right side of the title bar: generate and grid actions. The epoch test has its own buttons. */
export function GridActions() {
  const mode = useLab((s) => s.mode)
  const grid = useLab((s) => s.mode === 'epoch' ? undefined : findGrid(s, s.currentGrid[s.mode] ?? ''))
  const list = useLab((s) => s.gridList)
  if (mode === 'epoch') return null
  const previous = list?.find((t) => t.kind === mode && t.id !== grid?.id && t.cell > 0)
  const fresh = () => void writeGrid(mode, { ...EMPTY_GRID, test_prompts: grid?.definition?.test_prompts ?? firstPrompts('anima') }, true)
  return (
    <>
      {grid && <GenerateButton id={grid.id} counts={grid.counts} whenOk={grid.counts.total > 0 && <Button disabled>{t('Grid complete')}</Button>} />}
      <Button icon={MoreHorizontal} hint={t('Grid actions')} onClick={(e) => openMenu(e, [
        { name: t('New grid'), icon: Table2, disabled: !grid?.cells.length, run: fresh },
        { name: t('Back to the previous grid'), icon: Undo2, disabled: !previous, run: () => useLab.setState((s) => ({ currentGrid: { ...s.currentGrid, [mode]: previous!.id } })) }, '-',
        { name: t('Swap rows and columns'), run: () => useLab.setState((s) => ({ flipped: !s.flipped })) },
        { name: t('Save the grid as one image'), icon: Image, disabled: !grid?.cells.length, run: () => grid && void saveImage(grid.id) },
      ])} />
    </>
  )
}

async function saveImage(id: string): Promise<void> {
  const { flipped, eliminatedColumns } = useLab.getState()
  const grid = findGrid(useLab.getState(), id)!
  notify(t('Preparing the grid image'))
  const s = await attempt(() => api('POST /grids/{grid_id}/save', { path: { grid_id: id }, body: { convert: flipped, columns: eliminatedColumns ? null : grid.columns.filter((c) => c.status !== 'eliminated').map((c) => c.key) } }))
  if (s) notify(t('Saved: {name}', { name: s.path.split(/[\\/]/).at(-1) ?? '' }), { action: { name: t('Open folder'), run: () => void attempt(() => api('POST /show-in-folder', { body: { place: 'grid' } })) } })
}

function GridScreen({ mode }: { mode: GridMode }) {
  const id = useLab((s) => s.currentGrid[mode])
  const grid = useLab((s) => id ? s.grids[id] : undefined)
  const listReady = useLab((s) => !!s.gridList)
  const eliminatedColumns = useLab((s) => s.eliminatedColumns)
  const flipped = useLab((s) => s.flipped)
  const g = useTiles(grid)
  useEffect(() => { void readGridList() }, [])
  useEffect(() => { if (id) void readGrid(id) }, [id])
  const ready = listReady && (!id || !!grid)
  const eliminated = grid?.columns.filter((c) => c.status === 'eliminated').length ?? 0
  const finalist = grid?.columns.filter((c) => c.status === 'finalist') ?? []
  const actions = finalist.length === 1 && grid ? columnActions(grid.id, finalist[0]) : []
  return (
    <div className="lab">
      {ready ? <GridSetup key={mode} mode={mode} definition={grid?.definition} columns={grid?.columns ?? []} generated={!!grid?.cells.length} ready={ready} /> : <aside className="lab-setup" />}
      {!g || !g.grid.columns.length || !g.grid.rows.length ? <div className="empty full-size">{ready && <p>{g?.grid.columns.length ? t('Check at least one prompt') : mode === 'character' ? t('Add characters or LoRAs to compare') : t('Choose a character, then the setting to compare')}</p>}</div> : (
        <div className="lab-main">
          <div className="lab-bar">
            <CleanupRow grid={g.grid} />{g.grid.counts.missing > 0 && <span className="dim">{tn(g.grid.counts.total, '{n} image, {missing} missing, about {time}', '{n} images, {missing} missing, about {time}', { missing: g.grid.counts.missing, time: durationText(g.grid.counts.estimated_seconds) })}</span>}<span className="spacer" />
            {eliminated > 0 && <Button icon={eliminatedColumns ? EyeOff : Eye} onClick={() => useLab.setState({ eliminatedColumns: !eliminatedColumns })}>{eliminatedColumns ? t('Hide eliminated') : t('Show eliminated ({n})', { n: eliminated })}</Button>}
            <Button icon={Maximize2} hint={t('Review the images full screen')} shortcut="F11" disabled={!g.items.size} onClick={() => openFocus(g.grid.id)}>{t('Focus')}</Button>
          </div>
          <GridField g={g} flipped={flipped} onOpen={(row, column) => useLab.setState({ focus: { kind: 'review', grid: g.grid.id, view: 'single', row, column, fullScreen: false } })} />
          {actions.length > 0 && <div className="lab-winner"><Flag size={15} fill="currentColor" /><b>{finalist[0].label}</b><span className="spacer" />{actions.map((e, i) => <Button key={e.name} kind={i ? undefined : 'main'} onClick={e.run}>{e.name}</Button>)}</div>}
        </div>
      )}
    </div>
  )
}

/** A column's note, or the name to save it under */
function ColumnWindow() {
  const window = useColumnWindow((s) => s.window)
  if (!window) return null
  return <ColumnForm key={window.c.key} {...window} />
}
function ColumnForm({ kind, id, c }: NonNullable<ReturnType<typeof useColumnWindow.getState>['window']>) {
  const isVariant = !!c.definition.variant_id
  const [text, setText] = useState(kind === 'note' ? c.note : isVariant ? c.label.replace(/^\+ /, '') : guessFromName(fileName(c.file).name))
  const close = () => useColumnWindow.setState({ window: undefined })
  const save = () => {
    if (kind === 'note') void setMark(id, c.key, { note: text.trim() })
    else if (text.trim()) void applyColumn(id, c, { new: true, name: text.trim() })
    else return
    close()
  }
  const title = kind === 'note' ? t('Note for {name}', { name: c.label }) : isVariant ? t('Name of the new variant') : t('Name of the new character')
  return (
    <Window name={title} onClose={close} width={380}>
      <h2>{title}</h2><input className="field" data-first-focus="" aria-label={title} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save() } }} />
      <footer><Button onClick={close}>{t('Cancel')}</Button><Button kind="main" disabled={kind === 'name' && !text.trim()} onClick={save}>{t('Save')}</Button></footer>
    </Window>
  )
}

export function Lab() {
  const mode = useLab((s) => s.mode)
  const focus = useLab((s) => s.focus)
  const connection = useEngine((s) => s.engine.status === 'ready' ? s.engine.connection : 0)
  useEffect(() => listenEvent((o) => labEvent(o, currentGridId(useLab.getState()))), [])
  // The engine reconnected; events may have been missed.
  useEffect(() => { const id = currentGridId(useLab.getState()); if (connection && id) void readGrid(id) }, [connection])
  useEffect(() => () => useLab.setState({ focus: undefined }), [])
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      const s = useLab.getState()
      const id = currentGridId(s)
      if (e.key !== 'F11' || s.focus || layerOpen() || isWriting(e) || !id || !findGrid(s, id)?.cells.length) return
      e.preventDefault()
      openFocus(id)
    }
    addEventListener('keydown', press)
    return () => removeEventListener('keydown', press)
  }, [])
  return (
    <div className="body">
      {mode === 'epoch' ? <EpochTest /> : <GridScreen key={mode} mode={mode} />}
      {focus?.kind === 'review' && <Focus request={focus} />}{focus?.kind === 'blind' && <Blind project={focus.project} />}
      <ColumnWindow />
    </div>
  )
}
