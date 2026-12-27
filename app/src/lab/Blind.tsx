// Blind comparison: names are hidden and the order is shuffled in every row. The session lives in the engine and can be resumed.
// Image addresses carry only session, row and position, so the window never sees an epoch name before the result.
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowRight, X } from 'lucide-react'
import { api } from '../api/client'
import type { BlindSession, BlindRow } from '../api/types'
import { notifyError } from '../state/notification'
import { t, tn } from '../i18n'
import { requestImage } from '../image/cache'
import { ImagePane, useSettled, useFullWindow } from '../image/Viewer'
import { fullAddress } from '../image/item'
import { FIT, type Zoom } from '../image/zoom'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { layerOpen } from '../shared/Layer'
import { readProject, writeProject, written, useLab } from './state'
import { frameItem } from './view'
import { ScoreTable } from './Scores'

const TIE = -1
const SIZE = { w: 832, h: 1216 }
/** More options than this are split into two lines */
const SINGLE_ROW = 6

const optionUrl = (session: string, no: number, order: number) => `/m/blind/${session}/${no}/${order}`
const originalUrl = (r: BlindRow) => r.frame ? fullAddress(frameItem(r.dataset, r.frame, { width: SIZE.w, height: SIZE.h })) : undefined
const rowUrls = (session: string, r: BlindRow | undefined) =>
  r ? [...Array.from({ length: r.options }, (_, i) => optionUrl(session, r.no, i)), ...(r.frame ? [originalUrl(r)!] : [])] : []

export function Blind({ project }: { project: string }) {
  const p = useLab((s) => s.projects[project])
  const [session, setSession] = useState<BlindSession>()
  const [error, setError] = useState('')
  const [no, setNo] = useState(0)
  const [z, setZ] = useState<Zoom>(FIT)
  const [fullScreen, setFullScreen] = useState(true)
  const [line, wake] = useSettled()
  const root = useRef<HTMLDivElement>(null)
  const chain = useRef<Promise<unknown>>(Promise.resolve())
  useFullWindow(fullScreen)

  async function open(fresh: boolean) {
    setError('')
    setSession(undefined)
    try {
      // An epoch eliminated a moment ago must not be part of the session.
      await written(project)
      const resume = !fresh && useLab.getState().projects[project]?.blind
      const o = resume ? await api('GET /blind/{session}', { path: { session: resume } }) : await api('POST /epoch/{project}/blind', { path: { project }, body: {} })
      setNo(o.next ?? 0)
      setSession(o)
    } catch (h) { setError(h instanceof Error ? h.message : String(h)) }
  }
  // Development mode mounts twice; open only one session.
  const opened = useRef(false)
  useEffect(() => { root.current?.focus(); if (!opened.current) { opened.current = true; void open(false) } }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const rows = session?.rows ?? []
  const r = rows[no]
  const result = session?.finished && no >= rows.length ? session.result : undefined
  useEffect(() => {
    if (!session || !r) return
    let valid = true
    void Promise.all(rowUrls(session.id, r).map((a) => requestImage(a).promise)).then(() => { if (valid) rowUrls(session.id, rows[no + 1]).forEach(requestImage) })
    return () => { valid = false }
  }, [session?.id, no]) // eslint-disable-line react-hooks/exhaustive-deps

  const close = () => { useLab.setState({ focus: undefined }); void readProject(project) }
  function select(selection: number) {
    if (!session || !r || selection >= r.options) return
    const id = session.id
    setSession({ ...session, rows: rows.map((x) => x.no === r.no ? { ...x, selection } : x) })
    const next = no + 1
    setNo(next)
    // Choices are sent in order; one that cannot be saved is also undone on screen.
    chain.current = chain.current.then(() => api('POST /blind/{session}/select', { path: { session: id }, body: { no: r.no, selection } })).then((o) => {
      if (next < o.rows.length) return
      setSession(o)
      if (o.next !== null) setNo(o.next)
      else void readProject(project)
    }, (h: unknown) => { notifyError(h); setError(t('Your choice could not be saved. Close and open the comparison again; earlier choices are kept.')) })
  }
  const toDecision = () => { useLab.setState({ focus: undefined }); void writeProject(project, { step: 4 }) }
  const actualSize = () => setZ((o) => o.one ? FIT : { scale: 1, x: 0, y: 0, one: true })
  const shortcuts = (): Record<string, () => void> => ({
    ...Object.fromEntries(Array.from({ length: 9 }, (_, i) => [String(i + 1), () => select(i)])),
    e: () => select(TIE), Backspace: () => { if (!result) setNo(Math.max(0, no - 1)) }, z: actualSize, 0: () => setZ(FIT), F11: () => setFullScreen((t) => !t),
    Escape: close, Enter: () => { if (result) toDecision() },
  })
  const lastKeys = useRef(shortcuts)
  lastKeys.current = shortcuts
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (layerOpen() || e.ctrlKey || e.altKey) return
      if ((e.key === ' ' || e.key === 'Enter') && (e.target as HTMLElement).closest('button')) return
      const run = lastKeys.current()[e.key.length === 1 ? e.key.toLowerCase() : e.key]
      if (!run || (e.repeat && e.key.length === 1)) return
      e.preventDefault()
      e.stopPropagation()
      run()
    }
    addEventListener('keydown', press, true)
    return () => removeEventListener('keydown', press, true)
  }, [])

  const original = r && originalUrl(r)
  const pane = r ? r.options + (original ? 1 : 0) : 0
  const column = pane > SINGLE_ROW ? Math.ceil(pane / 2) : pane
  return createPortal(
    <div className={cx('viewer', !line && !!r && 'silent')} ref={root} tabIndex={-1} role="dialog" aria-label={t('Blind comparison')} onPointerMove={wake}>
      {error ? <div className="empty blind-result"><p>{error}</p><Button onClick={close}>{t('Close')}</Button></div>
        : result ? (
          <div className="blind-result">
            <h2>{t('Result')}</h2><p>{tn(result.row, 'Your choices in {n} row.', 'Your choices in {n} rows.')}{session!.left_out > 0 && ` ${tn(session!.left_out, '{n} cell was left out because it needs to be generated again.', '{n} cells were left out because they need to be generated again.')}`}</p>
            {p && <ScoreTable scores={result} columns={p.grid.columns} />}
            <footer><Button onClick={() => void open(true)}>{t('Start over')}</Button><button type="button" autoFocus className="button main" onClick={toDecision}>{t('Go to Decide')}<ArrowRight size={15} /></button></footer>
          </div>
        ) : r && (
          <>
            <div className="g-panes blind" style={{ gridTemplateColumns: `repeat(${column},minmax(0,1fr))` }}>
              {original && <ImagePane pane={{ address: original, size: SIZE, label: t('Original') }} z={z} setZ={setZ} />}
              {Array.from({ length: r.options }, (_, i) => (
                <ImagePane key={`${r.no}-${i}`} pane={{ address: optionUrl(session!.id, r.no, i), size: SIZE }} z={z} setZ={setZ} onClick={() => select(i)}>
                  <button type="button" className={cx('blind-select', r.selection === i && 'selected')} aria-label={t('Image {n} is best', { n: i + 1 })} onPointerDown={(e) => e.stopPropagation()} onPointerUp={(e) => e.stopPropagation()} onClick={() => select(i)}>{i + 1}</button>
                </ImagePane>
              ))}
            </div>
            <div className="g-line">
              <div className="g-left"><b>{t('Which one is best?')}</b><span>{t('{name}, seed {seed}', { name: r.name, seed: r.seed })}</span></div>
              <Button shortcut="E" hint="" active={r.selection === TIE} onClick={() => select(TIE)}>{t('Equal')}</Button>
              <div className="g-right"><span className="blind-counter">{no + 1}/{rows.length}</span>{no > 0 && <Button shortcut="Backspace" hint={t('Previous row')} onClick={() => setNo(no - 1)}>{t('Back')}</Button>}
                <button type="button" className="g-key" aria-pressed={!!z.one} data-hint={t('Actual pixels')} data-shortcut="Z" onClick={actualSize}>1:1</button><Button icon={X} hint={t('Close and continue later')} shortcut="Esc" onClick={close} /></div>
            </div>
          </>
        )}
    </div>, document.body)
}

export const openBlind = (project: string) => useLab.setState({ focus: { kind: 'blind', project } })
