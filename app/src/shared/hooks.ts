import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { api } from '../api/client'
import type { LoraDetail } from '../api/types'
import { notify, attempt, notifyError } from '../state/notification'
import { saveField, readDraft, storeDraft } from '../state/drafts'
import { t } from '../i18n'

export function useSize<T extends HTMLElement>(): [RefObject<T | null>, { w: number; h: number }] {
  const box = useRef<T>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setSize((b) => b.w === el.clientWidth && b.h === el.clientHeight ? b : { w: el.clientWidth, h: el.clientHeight })
    measure()
    const watching = new ResizeObserver(measure)
    watching.observe(el)
    return () => watching.disconnect()
  }, [])
  return [box, size]
}

export function useDelayed<T>(value: T, ms: number): T {
  const [d, setD] = useState(value)
  useEffect(() => { const z = setTimeout(() => setD(value), ms); return () => clearTimeout(z) }, [value, ms])
  return d
}

/** Enter pressed before the list arrives is kept and applied when it does. Returns [press, cancel]; cancel when the text changes. */
export function usePendingEnter(ready: boolean, select: () => void): [() => void, () => void] {
  const waiting = useRef(false)
  const last = useRef(select)
  last.current = select
  useEffect(() => {
    if (!ready || !waiting.current) return
    waiting.current = false
    last.current()
  }, [ready])
  return [() => { if (ready) last.current(); else waiting.current = true }, () => { waiting.current = false }]
}

const TEXT_DELAY_MS = 500
/** If saving takes longer than this, "Not saved yet" appears under the field. */
const DELAY_WARNING_MS = 1500

/** Text that saves as you type. onLeave: saves only on leaving the field. singleRow: the field name; a conflict is then asked
 * as a message, not under the field. Text that could not be saved stays in the field and on disk, and is sent when the
 * engine is back or the app reopens (state/drafts.ts). */
export function useInstantText(key: string, saved: string, save: (text: string) => Promise<unknown>, { onLeave = false, singleRow = '' }: { onLeave?: boolean; singleRow?: string } = {}) {
  const [first] = useState(() => {
    const d = readDraft(key)
    const waiting = !!d && d.text !== saved
    return { text: waiting ? d.text : saved, waiting, conflict: waiting && d.base !== saved, base: d?.base ?? saved }
  })
  const [text, setText] = useState(first.text)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(first.conflict)
  const [delayed, setDelayed] = useState(false)
  const status = useRef({ text: first.text, saved, base: first.base, waiting: first.waiting, conflict: first.conflict, save, running: Promise.resolve() })
  status.current.save = save
  const time = useRef<ReturnType<typeof setTimeout>>(undefined)

  // An outside change (undo, agent) does not overwrite unsaved text.
  useEffect(() => {
    status.current.saved = saved
    if (!status.current.waiting) { status.current.text = saved; setText(saved) }
  }, [saved])

  const draft = useCallback(() => { const d = status.current; storeDraft(key, () => d.waiting ? { text: d.text, base: d.base } : undefined) }, [key])

  /** Saves what is pending; saves of one field run in order. force: also over a record that changed meanwhile. */
  const process = useCallback((force = false): Promise<void> => {
    clearTimeout(time.current)
    const d = status.current
    if (!d.waiting || (d.conflict && !force)) return d.running
    if (d.conflict) { d.conflict = false; setConflict(false) }
    return d.running = d.running.then(async () => {
      if (!d.waiting) return
      const written = d.text
      const warning = setTimeout(() => setDelayed(true), DELAY_WARNING_MS)
      try {
        if (written !== d.saved) await d.save(written)
        d.base = written
        if (d.text === written) d.waiting = false
        draft()
        setError('')
      } catch (h) {
        setError(h instanceof Error ? h.message : String(h))
        notifyError(h)
      } finally { clearTimeout(warning); setDelayed(false) }
    })
  }, [draft])

  const write = useCallback((fresh: string) => {
    const d = status.current
    if (!d.waiting) d.base = d.saved
    d.text = fresh
    d.waiting = true
    setText(fresh)
    draft()
    clearTimeout(time.current)
    if (!onLeave) time.current = setTimeout(() => void process(), TEXT_DELAY_MS)
  }, [draft, process, onLeave])

  const cancel = useCallback(() => {
    const d = status.current
    d.text = d.saved
    d.waiting = d.conflict = false
    setConflict(false)
    setText(d.saved)
    setError('')
    draft()
  }, [draft])

  useEffect(() => {
    const drop = saveField(key, () => process())
    // Text left from the last session: sent if the record has not changed since, asked otherwise.
    if (first.waiting) {
      if (!first.conflict) void process()
      else if (singleRow) notify(t('{field}: your text was not saved, and the value has changed since', { field: singleRow }), { error: true, hint: first.text.slice(0, 80), action: { name: t('Save my text'), run: () => void process(true) } })
    }
    return () => { drop(); void process() }
  }, [process]) // eslint-disable-line react-hooks/exhaustive-deps
  return { text, write, process, cancel, error, conflict, delayed }
}

let numberId = 0

/** Slider: instant on screen, throttled to the engine. */
export function useInstantNumber(saved: number | null, save: (v: number) => Promise<unknown>) {
  const [local, setLocal] = useState<number>()
  const time = useRef<ReturnType<typeof setTimeout>>(undefined)
  const pending = useRef<number>(undefined)
  const last = useRef(save)
  last.current = save
  const send = useCallback(async () => {
    clearTimeout(time.current)
    const v = pending.current
    if (v === undefined) return
    pending.current = undefined
    await attempt(() => last.current(v))
    setLocal((y) => y === v ? undefined : y)
  }, [])
  // The last value is not lost when leaving the screen or quitting.
  useEffect(() => { const drop = saveField(`number:${++numberId}`, send); return () => { drop(); void send() } }, [send])
  const write = (v: number) => {
    setLocal(v)
    pending.current = v
    clearTimeout(time.current)
    time.current = setTimeout(() => void send(), 150)
  }
  return [local ?? saved ?? 0, write] as const
}

const loraCache = new Map<string, Promise<LoraDetail | undefined>>()

/** Note and link of a LoRA, read once per session. */
export function useLora(name: string | undefined): LoraDetail | undefined {
  const [detail, setDetail] = useState<LoraDetail>()
  useEffect(() => {
    setDetail(undefined)
    if (!name) return
    let valid = true
    if (!loraCache.has(name)) loraCache.set(name, api('GET /lora', { query: { name } }).catch(() => { loraCache.delete(name); return undefined }))
    void loraCache.get(name)!.then((a) => { if (valid) setDetail(a) })
    return () => { valid = false }
  }, [name])
  return detail
}
