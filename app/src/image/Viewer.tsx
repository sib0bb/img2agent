// Full-window viewer. The image takes the whole window; the control bar hides when the mouse rests.
// The source is a grid: in the Studio rows are jobs and columns images, in the Lab rows are prompts and columns epochs.
import { useCallback, useEffect, useRef, useState, type MouseEvent, type PointerEvent, type ReactNode, type WheelEvent } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import { shell } from '../api/shell'
import { useUi } from '../state/ui'
import { t } from '../i18n'
import { cx } from '../shared/format'
import { Button, Segmented } from '../shared/Controls'
import { useSize } from '../shared/hooks'
import { layerOpen } from '../shared/Layer'
import { requestImage, dropImages, useImage } from './cache'
import { beforeUrl, fullAddress, type ImageItem } from './item'
import { Canvas } from './Canvas'
import { actualScale, realScale, scrollTo, FIT, hold, zoomTo, type Size, type Dot, type Zoom } from './zoom'

export interface Location { row: number; column: number }
export type View = 'single' | 'two' | 'grid'

/** Text returned by run shows briefly on screen */
export interface ViewerKey { shortcut: string; name: string; run: () => string | void }

export interface ViewerProps {
  location: Location
  /** undefined outside the rows and columns */
  take: (k: Location) => ImageItem | undefined
  /** Where an arrow key leads; undefined when there is nowhere to go. Skipping eliminated columns happens here. */
  neighbor: (k: Location, dRow: number, dColumn: number) => Location | undefined
  onLocation: (k: Location) => void
  onClose: () => void
  /** Left of the bar: name and short info */
  title: ReactNode
  /** Pane label, also shown briefly when moving sideways */
  name: (k: Location) => string
  /** Shown briefly when moving up or down; name when missing */
  rowName?: (k: Location) => string
  /** Middle of the bar; the view switch when missing */
  actions?: ReactNode
  right?: ReactNode
  onMenu?: (e: MouseEvent, o: ImageItem) => void
  /** Image shown by the O key (dataset original) */
  original?: { item: ImageItem; name: string }
  /** What the O key says when this row has no original */
  noOriginal?: string
  /** single: goes from the grid to a single image */
  grid?: (single: () => void) => ReactNode
  firstView?: View
  extraKeys?: ViewerKey[]
  fullScreen?: boolean
  /** The control bar stays while typing */
  keepOpen?: boolean
}

const LINE_DURATION_MS = 1800
const TEXT_DURATION_MS = 1100

export interface Pane { address: string; size: Size; label?: string; previous?: string }

/** One image pane: the wheel zooms at the cursor, dragging pans, a click switches between 1:1 and fit. */
export function ImagePane({ pane, z, setZ, onMenu, onClick, children }: {
  pane: Pane; z: Zoom; setZ: (f: (z: Zoom) => Zoom) => void; onMenu?: (e: MouseEvent) => void
  /** Replaces the click while fitted (choosing in a blind comparison) */
  onClick?: () => void
  children?: ReactNode
}) {
  const [box, size] = useSize<HTMLDivElement>()
  const { bitmap, error } = useImage(pane.address)
  const previous = useImage(pane.previous)
  const drag = useRef<{ press: Dot; last: Dot; moved: boolean }>(undefined)
  const [crop, setCrop] = useState(50)
  // The real size is known once the file loads; it may be reduced or upscaled.
  const image = bitmap ? { w: bitmap.width, h: bitmap.height } : pane.size
  const ready = size.w > 0
  const dpr = devicePixelRatio
  const inPlace = ready ? hold(z, size, image, dpr) : z
  const scale = ready ? realScale(z, size, image, dpr) : 1

  const dot = (e: { clientX: number; clientY: number }): Dot => {
    const r = box.current!.getBoundingClientRect()
    return { x: e.clientX - r.left - r.width / 2, y: e.clientY - r.top - r.height / 2 }
  }
  function wheel(e: WheelEvent) {
    const n = dot(e)
    const multiplier = Math.exp(-Math.max(-120, Math.min(120, e.deltaY)) * 0.0016)
    setZ((o) => zoomTo(o, realScale(o, size, image, dpr) * multiplier, n, size, image, dpr))
  }
  function press(e: PointerEvent) {
    if (e.button) return
    box.current!.setPointerCapture(e.pointerId)
    drag.current = { press: { x: e.clientX, y: e.clientY }, last: { x: e.clientX, y: e.clientY }, moved: false }
  }
  function play(e: PointerEvent) {
    const d = drag.current
    if (!d) return
    if (Math.hypot(e.clientX - d.press.x, e.clientY - d.press.y) > 4) d.moved = true
    if (!d.moved) return
    const diff = { x: e.clientX - d.last.x, y: e.clientY - d.last.y }
    d.last = { x: e.clientX, y: e.clientY }
    setZ((o) => scrollTo(o, diff, size, image, dpr))
  }
  function drop(e: PointerEvent) {
    const d = drag.current
    drag.current = undefined
    if (!d || d.moved) return
    if (onClick && z === FIT) { onClick(); return }
    const n = dot(e)
    setZ((o) => o.one || o.scale > 1.001 ? FIT : zoomTo(o, actualScale(size, image, dpr), n, size, image, dpr, true))
  }
  const draw = { image, box: size, place: inPlace, scale }
  const putCrop = (v: number) => setCrop(Math.max(0, Math.min(100, v)))
  return (
    <div className="pane" ref={box} onWheel={wheel} onPointerDown={press} onPointerMove={play} onPointerUp={drop} onContextMenu={onMenu}>
      <Canvas {...draw} bitmap={bitmap} label={pane.label} />
      {!bitmap && <p className="pane-pending">{error ? t('The image could not be opened. It may have been deleted or moved.') : t('Loading')}</p>}
      {ready && pane.previous && (
        <>
          <div className="pane-before" style={{ clipPath: `inset(0 ${100 - crop}% 0 0)` }}><Canvas {...draw} bitmap={previous.bitmap} label={t('Before')} /></div>
          <div className="crop" style={{ left: `${crop}%` }} role="slider" aria-label={t('Before and after')} aria-valuenow={Math.round(crop)} aria-valuemin={0} aria-valuemax={100} tabIndex={0}
            onKeyDown={(e) => { const direction = { ArrowLeft: -3, ArrowRight: 3 }[e.key]; if (direction) { e.stopPropagation(); e.preventDefault(); putCrop(crop + direction) } }}
            onPointerDown={(e) => { e.stopPropagation(); e.currentTarget.setPointerCapture(e.pointerId) }} onPointerUp={(e) => e.stopPropagation()}
            onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) { e.stopPropagation(); putCrop((dot(e).x / size.w + 0.5) * 100) } }}><i /></div>
          <span className="pane-label left">{t('Before')}</span><span className="pane-label right">{t('After')}</span>
        </>
      )}
      {pane.label && <span className="pane-label left">{pane.label}</span>}{children}
    </div>
  )
}

/** The control bar hides when the mouse rests. */
export function useSettled(): [boolean, (e?: PointerEvent) => void] {
  const [open, setOpen] = useState(true)
  const time = useRef<ReturnType<typeof setTimeout>>(undefined)
  const last = useRef('')
  const wake = useCallback((e?: PointerEvent) => {
    // pointermove also fires without mouse movement when the element underneath changes; that must not wake the bar.
    const place = e ? `${e.clientX} ${e.clientY}` : ''
    if (e && last.current === place) return
    last.current = place || last.current
    setOpen(true)
    clearTimeout(time.current)
    time.current = setTimeout(() => setOpen(false), LINE_DURATION_MS)
  }, [])
  useEffect(() => { wake(); return () => clearTimeout(time.current) }, [wake])
  return [open, wake]
}

/** While the viewer is open the page behind pauses and the title bar buttons darken. */
export function useFullWindow(fullScreen: boolean): void {
  useEffect(() => {
    useUi.setState({ viewer: true })
    return () => { useUi.setState({ viewer: false }); shell.fullScreen(false); dropImages() }
  }, [])
  useEffect(() => shell.fullScreen(fullScreen), [fullScreen])
}

const size = (o: ImageItem): Size => ({ w: o.width, h: o.height })

export function Viewer(p: ViewerProps) {
  const [z, setZ] = useState<Zoom>(FIT)
  const [view, setView] = useState<View>(p.firstView ?? 'single')
  const [fixed, setFixed] = useState<{ item: ImageItem; name: string }>()
  const [inOriginal, setInOriginal] = useState(p.firstView === 'two' && !!p.original)
  const [flipped, setFlipped] = useState(false)
  const [help, setHelp] = useState(false)
  const [fullScreen, setFullScreen] = useState(!!p.fullScreen)
  const [text, setText] = useState('')
  const [line, wake] = useSettled()
  const root = useRef<HTMLDivElement>(null)
  const textTime = useRef<ReturnType<typeof setTimeout>>(undefined)
  useFullWindow(fullScreen)
  useEffect(() => { root.current?.focus(); return () => clearTimeout(textTime.current) }, [])

  const now = p.take(p.location)
  const left = inOriginal && p.original ? p.original : fixed
  const whisper = (t: string) => { setText(t); clearTimeout(textTime.current); textTime.current = setTimeout(() => setText(''), TEXT_DURATION_MS) }

  // Once the current image is ready its neighbors are decoded too, so the arrow keys never show an empty frame.
  const current = now && fullAddress(now)
  const original = p.original && fullAddress(p.original.item)
  useEffect(() => {
    if (!current) return
    let valid = true
    void requestImage(current).promise.then(() => {
      if (!valid) return
      if (original) requestImage(original)
      const two = p.neighbor(p.location, 0, 1)
      for (const k of [p.neighbor(p.location, 0, -1), p.neighbor(p.location, -1, 0), two && p.neighbor(two, 0, 1), p.neighbor(p.location, 1, 0), two]) {
        const o = k && p.take(k)
        if (o) requestImage(fullAddress(o))
      }
    })
    return () => { valid = false }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, original])

  function goTo(dRow: number, dColumn: number) {
    const k = p.neighbor(p.location, dRow, dColumn)
    if (!k) return
    p.onLocation(k)
    whisper(dRow && p.rowName ? p.rowName(k) : p.name(k))
  }
  function pin() {
    if (!now) return
    const remove = fixed?.item.key === now.key
    setFixed(remove ? undefined : { item: now, name: p.name(p.location) })
    setInOriginal(false)
    if (view !== 'grid') setView(remove ? 'single' : 'two')
    whisper(remove ? t('Unpinned') : t('{name} pinned', { name: p.name(p.location) }))
  }
  function selectView(g: View) {
    if (g === 'two' && !left) {
      if (p.original) setInOriginal(true)
      else if (now) setFixed({ item: now, name: p.name(p.location) })
    }
    setView(g)
  }
  const actualSize = () => setZ((o) => o.one ? FIT : { scale: 1, x: 0, y: 0, one: true })
  function shortcuts(): Record<string, () => void> {
    return {
      ArrowLeft: () => goTo(0, -1), ArrowRight: () => goTo(0, 1), ArrowUp: () => goTo(-1, 0), ArrowDown: () => goTo(1, 0),
      1: () => selectView('single'), 2: () => selectView('two'), z: actualSize, 0: () => setZ(FIT), s: pin,
      ' ': () => left && setFlipped(true), '?': () => setHelp((y) => !y), F11: () => setFullScreen((t) => !t),
      Escape: () => help ? setHelp(false) : p.onClose(),
      ...(p.grid ? { t: () => setView((g) => g === 'grid' ? 'single' : 'grid'), Enter: () => { if (view === 'grid') setView('single') } } : {}),
      ...(p.noOriginal && !p.original ? { o: () => whisper(p.noOriginal!) } : {}),
      ...(p.original ? { o: () => { setInOriginal(!inOriginal); setView(inOriginal ? fixed ? 'two' : 'single' : 'two') } } : {}),
      ...Object.fromEntries((p.extraKeys ?? []).map((t) => [t.shortcut.toLowerCase(), () => { const m = t.run(); if (m) whisper(m) }])),
    }
  }
  const lastKeys = useRef(shortcuts)
  lastKeys.current = shortcuts
  useEffect(() => {
    const press = (e: globalThis.KeyboardEvent) => {
      const target = e.target as HTMLElement
      if (layerOpen() || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || e.ctrlKey || e.altKey) return
      if ((e.key === ' ' || e.key === 'Enter') && target.closest('button')) return
      if (target.closest('[role=slider],[role=radiogroup]') && e.key.startsWith('Arrow')) return
      const run = lastKeys.current()[e.key.length === 1 ? e.key.toLowerCase() : e.key]
      if (!run) return
      e.preventDefault()
      e.stopPropagation()
      run()
    }
    const drop = (e: globalThis.KeyboardEvent) => { if (e.key === ' ') setFlipped(false) }
    const split = () => setFlipped(false)
    addEventListener('blur', split)
    addEventListener('keydown', press, true)
    addEventListener('keyup', drop, true)
    return () => { removeEventListener('blur', split); removeEventListener('keydown', press, true); removeEventListener('keyup', drop, true) }
  }, [])

  const shown = flipped && left ? left.item : now
  const pair = view === 'two' && !!left
  const lineOpen = line || help || !!p.keepOpen
  const helpRows: [string, string][] = [
    ['← →', p.grid ? t('Previous, next column') : t('Previous, next')], ['↑ ↓', p.grid ? t('Previous, next prompt and seed') : t('Row above, below')], [p.grid ? '1  2  T' : '1  2', p.grid ? t('Single, side by side, grid') : t('Single, side by side')], ['S', t('Pin and compare')],
    ...(p.original || p.noOriginal ? [['O', t('Original image')] as [string, string]] : []), [t('Space (hold)'), t('Swap with the pinned image in place')], ['Z', t('1:1 pixels')], ['0', t('Fit')], [t('Wheel'), t('Zoom at the cursor')],
    ...(p.extraKeys ?? []).map((t) => [t.shortcut.toUpperCase(), t.name] as [string, string]), ['F11', t('Full screen')], ['Esc', t('Close')],
  ]
  return createPortal(
    <div className={cx('viewer', !lineOpen && 'silent')} ref={root} tabIndex={-1} role="dialog" aria-label={t('Viewer')} onPointerMove={wake} data-view={view}>
      {view === 'grid' && p.grid ? <div className="g-grid">{p.grid(() => { setView('single'); root.current?.focus() })}</div> : (
        <div className="g-panes">
          {pair && <ImagePane pane={{ address: fullAddress(left.item), size: size(left.item), label: left.name }} z={z} setZ={setZ} />}
          {shown ? (
            <ImagePane z={z} setZ={setZ} onMenu={(e) => now && p.onMenu?.(e, now)} pane={{
              address: fullAddress(shown), size: size(shown), label: flipped && left ? left.name : pair ? p.name(p.location) : undefined,
              previous: view === 'single' && !flipped && shown.input ? beforeUrl(shown) : undefined,
            }} />
          ) : <p className="empty">{t('This image has not been generated yet')}</p>}
        </div>
      )}
      {text && view !== 'grid' && <div className={cx('g-text', pair && 'at-right')} role="status">{text}</div>}
      <div className="g-line">
        <div className="g-left">{p.title}</div>
        {p.actions ?? <Segmented small label={t('View')} value={view} onChange={selectView}
          options={[{ value: 'single', name: t('Single') }, { value: 'two', name: t('Side by side') }, ...(p.grid ? [{ value: 'grid' as const, name: t('Grid') }] : [])]} />}
        <div className="g-right">
          {z.one && view !== 'grid' && <span>{t('Original file, 1:1')}</span>}{p.right}
          {view !== 'grid' && <button type="button" className="g-key" aria-pressed={!!z.one} data-hint={t('Actual pixels')} data-shortcut="Z" onClick={actualSize}>1:1</button>}
          <button type="button" className="g-key" aria-label={t('Keyboard shortcuts')} aria-pressed={help} onClick={() => setHelp(!help)}>?</button>
          <Button icon={X} hint={t('Close')} shortcut="Esc" onClick={p.onClose} />
        </div>
      </div>
      {help && <div className="g-help"><dl>{helpRows.map(([t, name]) => <div key={t}><dt>{t}</dt><dd>{name}</dd></div>)}</dl></div>}
    </div>, document.body)
}
