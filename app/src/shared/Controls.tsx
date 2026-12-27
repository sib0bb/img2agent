// Basic controls. All work with the keyboard; hints and shortcuts come from data-hint and data-shortcut.
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react'
import { Minus, Plus, type LucideIcon } from 'lucide-react'
import { cx, number } from './format'
import { t } from '../i18n'

export interface ButtonProps {
  icon?: LucideIcon
  children?: ReactNode
  onClick?: (e: MouseEvent<HTMLButtonElement>) => void
  kind?: 'main' | 'plain' | 'fill' | 'danger'
  hint?: string
  shortcut?: string
  disabled?: boolean
  /** The layer it opens is visible, or the option is on */
  active?: boolean
  fullIcon?: boolean
  className?: string
  name?: string
}

export function Button({ icon: Icon, children, onClick, kind, hint, shortcut, disabled, active, fullIcon, className, name }: ButtonProps) {
  return (
    <button type="button" className={cx('button', kind, active && 'active', !children && 'icon', className)} onClick={onClick} disabled={disabled}
      data-hint={hint} data-shortcut={shortcut} aria-label={name ?? (children ? undefined : hint)} aria-pressed={active}>
      {Icon && <Icon size={16} strokeWidth={1.75} fill={fullIcon ? 'currentColor' : 'none'} />}{children}
    </button>
  )
}

export const LinkButton = ({ children, onClick, name }: { children: ReactNode; onClick: () => void; name?: string }) =>
  <button type="button" className="link-button" onClick={onClick} aria-label={name}>{children}</button>

export interface Option<T extends string> { value: T; name: ReactNode; shortcut?: string; disabled?: boolean; hint?: string }

export function Segmented<T extends string>({ value, options, onChange, small, label }: {
  value: T; options: Option<T>[]; onChange: (v: T) => void; small?: boolean; label: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState<CSSProperties>({ opacity: 0 })
  const signature = options.map((s) => s.value).join()
  useLayoutEffect(() => {
    const el = box.current!
    const measure = () => {
      const b = el.querySelector<HTMLElement>('[aria-checked=true]')
      setPlace(b ? { width: b.offsetWidth, transform: `translateX(${b.offsetLeft}px)` } : { opacity: 0 })
    }
    measure()
    const watching = new ResizeObserver(measure)
    watching.observe(el)
    return () => watching.disconnect()
  }, [value, signature])
  function arrows(e: KeyboardEvent) {
    const direction = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
    if (!direction) return
    e.preventDefault()
    e.stopPropagation()
    const open = options.filter((s) => !s.disabled)
    const i = open.findIndex((s) => s.value === value)
    onChange(open[(i + direction + open.length) % open.length].value)
    requestAnimationFrame(() => box.current?.querySelector<HTMLElement>('[aria-checked=true]')?.focus())
  }
  return (
    <div className={cx('segmented', small && 'small')} role="radiogroup" aria-label={label} ref={box} onKeyDown={arrows}>
      <span className="segmented-place" style={place} />
      {options.map((s) => (
        <button key={s.value} type="button" role="radio" aria-checked={s.value === value} tabIndex={s.value === value ? 0 : -1} disabled={s.disabled}
          onClick={() => onChange(s.value)} data-hint={s.hint ?? (s.shortcut && '')} data-shortcut={s.shortcut}>{s.name}</button>
      ))}
    </div>
  )
}

export const Switch = ({ open, onChange, label, disabled }: { open: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) => (
  <button type="button" role="switch" aria-checked={open} aria-label={label} className="switch" disabled={disabled} onClick={() => onChange(!open)}><i /></button>
)

export function Slider({ value, min, max, step, onChange, label, reset }: {
  value: number; min: number; max: number; step: number; onChange: (v: number) => void; label: string
  /** On double click */
  reset?: () => void
}) {
  const ratio = Math.max(0, Math.min(1, (value - min) / (max - min)))
  return (
    <input type="range" className="slider" aria-label={label} min={min} max={max} step={step} value={value}
      style={{ '--ratio': `${ratio * 100}%` } as CSSProperties} onChange={(e) => onChange(Number(e.target.value))} onDoubleClick={reset} />
  )
}

/** Shows a decimal point and also accepts a comma. Arrow keys step the value. Empty returns undefined. */
export function NumberField({ value, onChange, step = 1, min = 0, max = 1e16, placeholder, label, wide }: {
  value?: number | null; onChange: (v: number | undefined) => void; step?: number; min?: number; max?: number
  /** Value shown while empty */
  placeholder?: string
  label: string; wide?: boolean
}) {
  const show = (v?: number | null) => v === undefined || v === null ? '' : number(v)
  const [text, setText] = useState(show(value))
  useEffect(() => setText(show(value)), [value])
  const clamp = (v: number) => Math.min(max, Math.max(min, v))
  function commit() {
    const typed = text.trim()
    if (typed === show(value)) return
    if (!typed) { onChange(undefined); setText(show(value)); return }
    const v = Number(typed.replace(',', '.'))
    if (Number.isNaN(v)) { setText(show(value)); return }
    onChange(clamp(v))
    setText(show(clamp(v)))
  }
  function onKey(e: KeyboardEvent) {
    if (e.key === 'Enter' && !e.ctrlKey) commit()
    const direction = { ArrowUp: 1, ArrowDown: -1 }[e.key]
    if (!direction) return
    e.preventDefault()
    const now = value ?? (Number((placeholder ?? '').replace(',', '.')) || 0)
    onChange(Number(clamp(now + direction * step).toFixed(3)))
  }
  return (
    <input className={cx('field number', wide && 'wide')} inputMode="decimal" aria-label={label} placeholder={placeholder} value={text} data-number=""
      onChange={(e) => setText(e.target.value)} onBlur={commit} onFocus={(e) => e.target.select()} onKeyDown={onKey} />
  )
}

export function Counted({ value, onChange, min = 1, max = 99, label = t('Count') }: { value: number; onChange: (n: number) => void; min?: number; max?: number; label?: string }) {
  return (
    <span className="counted">
      <button type="button" aria-label={t('Decrease')} disabled={value <= min} onClick={() => onChange(value - 1)}><Minus size={14} /></button>
      <NumberField label={label} min={min} max={max} value={value} onChange={(v) => v && onChange(Math.round(v))} />
      <button type="button" aria-label={t('Increase')} disabled={value >= max} onClick={() => onChange(value + 1)}><Plus size={14} /></button>
    </span>
  )
}

export function List({ value, options, onChange, label, disabled }: {
  value: string; options: (string | [string, string])[]; onChange: (v: string) => void; label: string; disabled?: boolean
}) {
  return (
    <span className="list">
      <select aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {options.map((s) => { const [d, name] = typeof s === 'string' ? [s, s] : s; return <option key={d} value={d}>{name}</option> })}
      </select>
    </span>
  )
}

export const Row = ({ name, children, changed, note }: { name: string; children: ReactNode; changed?: boolean; note?: ReactNode }) => (
  <div className={cx('row', changed && 'changed')}><span className="row-name">{name}{note && <small>{note}</small>}</span><span className="row-value">{children}</span></div>
)

const openSections = new Map<string, boolean>()

/** Stays open or closed when the screen changes. */
export function Section({ name, right, children, open: first = true, storeKey = name }: { name: string; right?: ReactNode; children: ReactNode; open?: boolean; storeKey?: string }) {
  const [open, setOpen] = useState(openSections.get(storeKey) ?? first)
  return (
    <section className={cx('section', open && 'open')}>
      <header>
        <button type="button" className="section-name" aria-expanded={open} onClick={() => { openSections.set(storeKey, !open); setOpen(!open) }}>
          <svg width="9" height="9" viewBox="0 0 10 10"><path d="M3 1l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>{name}
        </button>{right}
      </header>
      {open && <div className="section-inner">{children}</div>}
    </section>
  )
}

export const Label = ({ children }: { children: ReactNode }) => children ? <span className="label">{children}</span> : null
