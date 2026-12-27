// State kept across restarts: the prompt, unfinished forms, the view. A lost window or a crash does not lose text.
import type { StoreApi } from 'zustand'
import { shell } from '../api/shell'

const DELAY_MS = 250
const pending = new Map<string, () => void>()
let timer: ReturnType<typeof setTimeout> | undefined

export function writeNow(): void {
  clearTimeout(timer)
  timer = undefined
  if (!pending.size) return
  for (const write of pending.values()) write()
  pending.clear()
  shell.save()
}

/** A value of undefined deletes the record. */
export function persist(name: string, value: () => unknown): void {
  pending.set(name, () => {
    const d = value()
    if (d === undefined) localStorage.removeItem(name)
    else localStorage.setItem(name, JSON.stringify(d))
  })
  timer ??= setTimeout(writeNow, DELAY_MS)
}

export function read<T>(name: string): T | undefined {
  try { return JSON.parse(localStorage.getItem(name) ?? 'null') as T ?? undefined } catch { return undefined }
}

/** Stores the chosen part of a store and restores it on start. */
export function makePersistent<T extends object, P extends Partial<T>>(name: string, store: StoreApi<T>, part: (s: T) => P): void {
  const old = read<P>(name)
  if (old) store.setState(old as Partial<T>)
  let previous = JSON.stringify(part(store.getState()))
  store.subscribe((s) => {
    const now = JSON.stringify(part(s))
    if (now === previous) return
    previous = now
    persist(name, () => part(store.getState()))
  })
}

addEventListener('pagehide', writeNow)
document.addEventListener('visibilitychange', () => { if (document.hidden) writeNow() })
