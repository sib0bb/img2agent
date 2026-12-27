// Every prompt box: Danbooru tag completion with a list at the cursor.
import { useEffect, useRef, useState, type ClipboardEvent, type DragEvent, type KeyboardEvent, type Ref } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../api/client'
import type { TagSuggestion } from '../api/types'
import { cx } from './format'
import { findPart, writeTag, type Part } from './tagPart'
import { language, t } from '../i18n'

const DELAY_MS = 90
const LIST = { width: 300, row: 28 }

/** Cursor position on screen, measured with an invisible copy of the text. */
function cursorPlace(el: HTMLTextAreaElement, location: number): { x: number; y: number; row: number } {
  const style = getComputedStyle(el)
  const copy = document.createElement('div')
  for (const name of ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'padding', 'boxSizing', 'fontFeatureSettings'] as const) copy.style[name] = style[name]
  Object.assign(copy.style, { position: 'fixed', visibility: 'hidden', whiteSpace: 'pre-wrap', overflowWrap: 'break-word', width: `${el.clientWidth}px`, left: '0', top: '0' })
  copy.textContent = el.value.slice(0, location)
  const mark = document.createElement('span')
  mark.textContent = '\u200b'
  copy.append(mark)
  document.body.append(copy)
  const r = el.getBoundingClientRect()
  const result = { x: r.left + mark.offsetLeft, y: r.top + mark.offsetTop - el.scrollTop, row: mark.offsetHeight }
  copy.remove()
  return result
}

/** Inserts text at the cursor so that the browser's own undo (Ctrl+Z) keeps working. */
export function writeText(el: HTMLTextAreaElement, press: number, last: number, text: string): void {
  el.focus()
  el.setSelectionRange(press, last)
  document.execCommand('insertText', false, text)
}

const shortNumber = (n: number) => n.toLocaleString(language(), { notation: 'compact' })

export function PromptField({ value, onChange, onBlur, className, fieldRef, row, ...extra }: {
  value: string; onChange: (v: string) => void; onBlur?: () => void; className?: string; fieldRef?: Ref<HTMLTextAreaElement>; row?: number
  placeholder?: string; 'aria-label': string; 'data-prompt'?: string; 'data-history'?: string
  onDrop?: (e: DragEvent<HTMLTextAreaElement>) => void; onPaste?: (e: ClipboardEvent<HTMLTextAreaElement>) => void
}) {
  const field = useRef<HTMLTextAreaElement>(null)
  const [suggestion, setSuggestion] = useState<{ part: Part; list: TagSuggestion[]; x: number; y: number; selected: number }>()
  const request = useRef<AbortController>(undefined)
  const time = useRef<ReturnType<typeof setTimeout>>(undefined)
  const close = () => { clearTimeout(time.current); request.current?.abort(); setSuggestion(undefined) }
  useEffect(() => close, [])

  function search() {
    const el = field.current!
    clearTimeout(time.current)
    request.current?.abort()
    const part = el.selectionStart === el.selectionEnd ? findPart(el.value, el.selectionStart) : undefined
    if (!part) { setSuggestion(undefined); return }
    time.current = setTimeout(async () => {
      const stop = request.current = new AbortController()
      const list = await api('GET /tag', { query: { q: part.text.trim(), count: 8 }, signal: stop.signal }).catch(() => [])
      if (stop.signal.aborted) return
      const full = list.length === 1 && list[0].tag === part.text.trim()
      if (!list.length || full || document.activeElement !== el) { setSuggestion(undefined); return }
      const place = cursorPlace(el, part.press)
      const size = list.length * LIST.row + 10
      const y = place.y + place.row + 4
      setSuggestion({ part, list, selected: 0, x: Math.min(place.x, innerWidth - LIST.width - 8), y: y + size > innerHeight - 8 ? place.y - size - 4 : y })
    }, DELAY_MS)
  }

  function select(t: TagSuggestion) {
    if (!suggestion) return
    const el = field.current!
    const fresh = writeTag(el.value, suggestion.part, t.tag)
    writeText(el, suggestion.part.press, fresh.last, fresh.text)
    close()
  }

  function onKey(e: KeyboardEvent) {
    if (!suggestion || e.ctrlKey || e.altKey) return
    const direction = { ArrowDown: 1, ArrowUp: -1 }[e.key]
    if (direction) setSuggestion({ ...suggestion, selected: (suggestion.selected + direction + suggestion.list.length) % suggestion.list.length })
    else if (e.key === 'Enter' || e.key === 'Tab') select(suggestion.list[suggestion.selected])
    else if (e.key === 'Escape') close()
    else { if (/^(Arrow(Left|Right)|Home|End)$/.test(e.key)) close(); return }
    e.preventDefault()
    e.stopPropagation()
  }

  return (
    <>
      <textarea {...extra} className={className} value={value} rows={row} spellCheck={false} aria-autocomplete="list" aria-expanded={!!suggestion}
        ref={(el) => { field.current = el; if (typeof fieldRef === 'function') fieldRef(el); else if (fieldRef) fieldRef.current = el }}
        onChange={(e) => { onChange(e.target.value); search() }} onKeyDown={onKey} onBlur={() => { close(); onBlur?.() }} onScroll={() => suggestion && close()} onClick={() => suggestion && close()} />
      {suggestion && createPortal(
        <div className="suggestions" role="listbox" aria-label={t('Tag suggestions')} style={{ left: suggestion.x, top: suggestion.y, width: LIST.width }}>
          {suggestion.list.map((t, i) => (
            <button key={t.tag} type="button" role="option" tabIndex={-1} aria-selected={i === suggestion.selected} className={cx(i === suggestion.selected && 'selected')}
              onPointerDown={(e) => { e.preventDefault(); select(t) }} onPointerMove={() => i !== suggestion.selected && setSuggestion({ ...suggestion, selected: i })}>
              <span>{t.tag.replace(/\\/g, '')}</span>{t.alias && <small>{t.alias}</small>}<em>{shortNumber(t.count)}</em>
            </button>
          ))}
        </div>, document.body)}
    </>
  )
}
