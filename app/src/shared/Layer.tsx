// Layers: popover, menu, confirmation and tooltip. Focus stays inside and returns on close (focus.ts).
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { LucideIcon } from 'lucide-react'
import { create } from 'zustand'
import { cx } from './format'
import { Button } from './Controls'
import { restoreFocus } from './focus'
import { t } from '../i18n'

export interface Anchor { x: number; y: number; w: number; h: number }
export function takeAnchor(e: { currentTarget: Element }): Anchor {
  const r = e.currentTarget.getBoundingClientRect()
  return { x: r.left, y: r.top, w: r.width, h: r.height }
}

const GAP = 8
const FOCUSABLE = 'button:not([disabled]):not([tabindex="-1"]),input:not([hidden]),select,textarea,[tabindex="0"]'

function holdFocus(e: globalThis.KeyboardEvent, el: HTMLElement): void {
  if (e.key !== 'Tab') return
  const all = [...el.querySelectorAll<HTMLElement>(FOCUSABLE)]
  if (!all.length) return
  const i = all.indexOf(document.activeElement as HTMLElement)
  if (e.shiftKey ? i <= 0 : i === all.length - 1) { e.preventDefault(); all[e.shiftKey ? all.length - 1 : 0].focus() }
}

const topmost = () => [...document.querySelectorAll('.layer')].at(-1)
/** A popover, menu or window is open: page shortcuts should wait. */
export const layerOpen = () => !!document.querySelector('.layer')

/** Esc, focus and outside clicks. outside: whether this click closes the layer. */
function useLayer(close: () => void, outside: (e: PointerEvent) => boolean) {
  const box = useRef<HTMLDivElement>(null)
  const last = useRef(close)
  const ask = useRef(outside)
  useEffect(() => { last.current = close; ask.current = outside })
  useEffect(() => {
    const el = box.current!
    const previous = document.activeElement as HTMLElement | null
    ;(el.querySelector<HTMLElement>('[data-first-focus]') ?? el).focus({ preventScroll: true })
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (topmost() !== el) return
      if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); last.current() } else holdFocus(e, el)
    }
    const press = (e: PointerEvent) => {
      const target = e.target as Element
      if (topmost() === el && !el.contains(target) && ask.current(e)) last.current()
    }
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('pointerdown', press, true)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      document.removeEventListener('pointerdown', press, true)
      restoreFocus(previous)
    }
  }, [])
  return box
}

export function Popover({ anchor, onClose, children, width, className, direction = 'bottom', name }: {
  anchor: Anchor; onClose: () => void; children: ReactNode; width?: number; className?: string; direction?: 'bottom' | 'top'; name: string
}) {
  // The button that opened the popover also closes it; closing here too would open it again.
  const box = useLayer(onClose, (e) => !anchor.w || e.clientX < anchor.x || e.clientX > anchor.x + anchor.w || e.clientY < anchor.y || e.clientY > anchor.y + anchor.h)
  const [style, setStyle] = useState<CSSProperties>({ opacity: 0 })
  useLayoutEffect(() => {
    const el = box.current!
    const place = () => {
      const { offsetWidth: w, offsetHeight: h } = el
      const overflowsBelow = anchor.y + anchor.h + GAP + h > innerHeight - GAP
      const above = direction === 'top' || (overflowsBelow && anchor.y - GAP - h > GAP)
      const x = Math.max(GAP, Math.min(innerWidth - w - GAP, anchor.x))
      const y = Math.max(GAP, Math.min(innerHeight - h - GAP, above ? anchor.y - GAP - h : anchor.y + anchor.h + GAP))
      setStyle({ left: x, top: y, transformOrigin: `${Math.max(0, Math.min(w, anchor.x + anchor.w / 2 - x))}px ${above ? h : 0}px` })
    }
    place()
    const watching = new ResizeObserver(place)
    watching.observe(el)
    addEventListener('resize', place)
    return () => { watching.disconnect(); removeEventListener('resize', place) }
  }, [anchor.x, anchor.y, anchor.w, anchor.h, direction, box])
  return createPortal(
    <div ref={box} tabIndex={-1} role="dialog" aria-label={name} className={cx('layer popover', className)} style={{ width: width, ...style }}>{children}</div>,
    document.body)
}

/** Centered window over a dimmed page. An outside click does not close it, so unfinished text is not lost. */
export function Window({ name, onClose, children, width = 480, className }: { name: string; onClose: () => void; children: ReactNode; width?: number; className?: string }) {
  const box = useLayer(onClose, () => false)
  return createPortal(
    <div className="backdrop"><div ref={box} tabIndex={-1} role="dialog" aria-modal aria-label={name} className={cx('layer window', className)} style={{ width: width }}>{children}</div></div>,
    document.body)
}

// --- Menu ---

export type MenuItem = '-' | { name: string; icon?: LucideIcon; shortcut?: string; danger?: boolean; disabled?: boolean; run: () => void }
const useMenu = create<{ menu?: { anchor: Anchor; items: MenuItem[] } }>()(() => ({}))

/** Opens at the cursor on right click, below the button otherwise. */
export const showMenu = (anchor: Anchor, items: MenuItem[]) => useMenu.setState({ menu: { anchor, items } })
export function openMenu(e: MouseEvent, items: MenuItem[]): void {
  e.preventDefault()
  e.stopPropagation()
  const anchor = e.type === 'contextmenu' ? { x: e.clientX, y: e.clientY - GAP, w: 0, h: 0 } : takeAnchor(e)
  showMenu(anchor, items)
}

export function MenuLayer() {
  const menu = useMenu((s) => s.menu)
  if (!menu) return null
  const close = () => useMenu.setState({ menu: undefined })
  function arrows(e: KeyboardEvent<HTMLDivElement>) {
    const direction = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (!direction) return
    e.preventDefault()
    const d = [...e.currentTarget.querySelectorAll<HTMLElement>('button:not([disabled])')]
    d[(d.indexOf(document.activeElement as HTMLElement) + direction + d.length) % d.length]?.focus()
  }
  return (
    <Popover key={`${menu.anchor.x}-${menu.anchor.y}`} anchor={menu.anchor} onClose={close} className="menu" name={t('Menu')}>
      <div role="menu" onKeyDown={arrows}>
        {menu.items.map((o, i) => o === '-' ? <hr key={i} /> : (
          <button key={i} type="button" role="menuitem" data-first-focus={i === 0 ? '' : undefined} disabled={o.disabled} className={cx(o.danger && 'danger')}
            onClick={() => { close(); o.run() }}>
            {o.icon ? <o.icon size={15} strokeWidth={1.75} /> : <span className="no-icon" />}<span>{o.name}</span>{o.shortcut && <kbd>{o.shortcut}</kbd>}
          </button>
        ))}
      </div>
    </Popover>
  )
}

// --- Confirmation ---

interface ApprovalQuestion { title: string; text?: string; yes: string; danger?: boolean; answer: (yes: boolean) => void }
const useApproval = create<{ question?: ApprovalQuestion }>()(() => ({}))

/** Only for actions that cannot be undone. */
export const askApproval = (question: Omit<ApprovalQuestion, 'answer'>) => new Promise<boolean>((answer) => useApproval.setState({ question: { ...question, answer } }))

export function ApprovalLayer() {
  const question = useApproval((s) => s.question)
  if (!question) return null
  const finish = (yes: boolean) => { useApproval.setState({ question: undefined }); question.answer(yes) }
  return (
    <Window name={question.title} onClose={() => finish(false)} width={380} className="approval">
      <h2>{question.title}</h2>{question.text && <p>{question.text}</p>}
      <footer>
        <Button onClick={() => finish(false)}>{t('Cancel')}</Button>
        <button type="button" data-first-focus="" className={cx('button', question.danger ? 'danger' : 'main')} onClick={() => finish(true)}>{question.yes}</button>
      </footer>
    </Window>
  )
}

// --- Tooltip ---

const HINT_DELAY_MS = 500

export function HintLayer() {
  const [hint, setHint] = useState<{ text: string; shortcut?: string; x: number; y: number; onTop: boolean }>()
  useEffect(() => {
    let time: ReturnType<typeof setTimeout>
    let lastShows = 0
    const come = (e: Event) => {
      const el = (e.target as Element | null)?.closest?.<HTMLElement>('[data-hint]')
      clearTimeout(time)
      setHint(undefined)
      if (!el || (e.type === 'focusin' && !el.matches(':focus-visible'))) return
      time = setTimeout(() => {
        if (!el.isConnected) return
        const r = el.getBoundingClientRect()
        const onTop = r.bottom > innerHeight - 60
        lastShows = Date.now()
        setHint({ text: el.dataset.hint ?? '', shortcut: el.dataset.shortcut, onTop, x: Math.max(80, Math.min(innerWidth - 80, r.left + r.width / 2)), y: onTop ? r.top - 6 : r.bottom + 6 })
      }, Date.now() - lastShows < 600 ? 60 : HINT_DELAY_MS)
    }
    const goTo = () => { clearTimeout(time); setHint(undefined) }
    const enter = ['pointerover', 'focusin'] as const
    const leave = ['pointerdown', 'keydown', 'wheel'] as const
    enter.forEach((o) => document.addEventListener(o, come))
    leave.forEach((o) => document.addEventListener(o, goTo, { passive: true }))
    return () => {
      clearTimeout(time)
      enter.forEach((o) => document.removeEventListener(o, come))
      leave.forEach((o) => document.removeEventListener(o, goTo))
    }
  }, [])
  if (!hint || (!hint.text && !hint.shortcut)) return null
  return <div className={cx('hint', hint.onTop && 'on-top')} role="tooltip" style={{ left: hint.x, top: hint.y }}>{hint.text}{hint.shortcut && <kbd>{hint.shortcut}</kbd>}</div>
}
