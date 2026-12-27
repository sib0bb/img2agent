// Fields being edited. Text that could not be saved stays on disk as a draft and is sent on quit, when the engine is back
// and on the next start. If the record changed meanwhile it is not overwritten; the user decides.
import { pendingWrites } from '../api/client'
import { notify } from './notification'
import { writeNow, read, persist } from './persistent'
import { t } from '../i18n'

/** base: the saved text when typing began */
export interface Draft { text: string; base?: string }

const PREFIX = 'draft:'
export const readDraft = (key: string): Draft | undefined => {
  const t = read<Draft | string>(PREFIX + key)
  return typeof t === 'string' ? { text: t } : t
}
/** Asked at the moment of writing: undefined deletes the draft. */
export const storeDraft = (key: string, value: () => Draft | undefined) => persist(PREFIX + key, value)

/** "Save pending now" functions of the fields on screen */
const fields = new Map<string, () => Promise<void>>()
export function saveField(key: string, flush: () => Promise<void>): () => void {
  fields.set(key, flush)
  return () => { if (fields.get(key) === flush) fields.delete(key) }
}
export const sendFields = () => Promise.allSettled([...fields.values()].map((f) => f()))

/** Before quitting or reloading. Without the engine it does not wait: the text goes to disk as a draft. */
export async function flushAll(engineReady: boolean): Promise<void> {
  // Fields that save only on leaving should save too.
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  writeNow()
  if (engineReady) {
    await sendFields()
    await pendingWrites()
  }
  writeNow()
}

/** How to save the draft of a field that is not on screen. read: the current record; undefined: the record is gone. */
export interface Rescuer { name: () => string; read: () => Promise<string | undefined>; write: (text: string) => Promise<unknown>; show?: () => void }

/** On start: drafts left from the last session. rescuer returns undefined for unknown keys; those fields send their own when opened. */
export async function rescueDrafts(rescuer: (key: string) => Rescuer | undefined): Promise<void> {
  const keys = Object.keys(localStorage).filter((k) => k.startsWith(PREFIX)).map((k) => k.slice(PREFIX.length))
  for (const key of keys) {
    const draft = readDraft(key)
    const k = draft && !fields.has(key) ? rescuer(key) : undefined
    if (!draft || !k) continue
    try {
      const now = await k.read()
      if (now === undefined || fields.has(key)) continue
      if (now === draft.text) { storeDraft(key, () => undefined); continue }
      if (draft.base !== now) {
        notify(t('{field}: you have unsaved text, and the value has changed since', { field: k.name() }), { error: true, action: k.show && { name: t('Show'), run: k.show } })
        continue
      }
      await k.write(draft.text)
      storeDraft(key, () => undefined)
      notify(t('{field}: your last text was saved', { field: k.name() }))
    } catch { /* the draft stays; tried again when the field opens or on the next start */ }
  }
}
