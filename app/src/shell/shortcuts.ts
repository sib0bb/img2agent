// Shortcuts that work everywhere. Screen-specific ones live in their screens.
import { useEffect } from 'react'
import { goToArea, openInspector, useUi } from '../state/ui'
import { stopRunning } from '../state/jobs'
import { undo, redo } from '../state/characters'
import { generate } from '../state/studio'
import { layerOpen } from '../shared/Layer'
import { FIELDS } from './areas'

export const isWriting = (e: KeyboardEvent) => {
  const h = e.target as HTMLElement
  return /^(INPUT|TEXTAREA|SELECT)$/.test(h.tagName) && (h as HTMLInputElement).type !== 'range'
}

/** Runs at once if the screen is already open, so letters typed right after the shortcut land in the right place. */
const find = (picker: string, run: (el: HTMLElement) => void) => {
  const take = () => document.querySelector<HTMLElement>(picker)
  const el = take()
  if (el) run(el)
  else requestAnimationFrame(() => { const y = take(); if (y) run(y) })
}
const click = (picker: string) => find(picker, (el) => el.click())
const focus = (picker: string) => find(picker, (el) => el.focus())

/** In an unchanged character field Ctrl+Z belongs to the app history; after typing it undoes the text first. */
function appOwnsUndo(e: KeyboardEvent): boolean {
  if (!isWriting(e)) return true
  const h = e.target as HTMLElement
  return h.dataset.number !== undefined || (h.dataset.history !== undefined && h.dataset.written === undefined)
}

function press(e: KeyboardEvent): void {
  const s = useUi.getState()
  const key = e.key.toLowerCase()
  const run = (f: () => void) => { e.preventDefault(); f() }
  // Browser leftovers: reload, save, print.
  if (e.key === 'F5' || (e.ctrlKey && ['r', 'g', 'u', 's'].includes(key))) { e.preventDefault(); return }
  if (s.viewer) return
  if (!e.ctrlKey || e.altKey) return
  if (key === 'k') return run(() => useUi.setState({ palette: !s.palette }))
  if (s.palette) return
  if (key === '.') return run(() => void stopRunning())
  if (key === 'j') return run(() => useUi.setState({ queueOpen: !s.queueOpen }))
  if ((key === 'z' || key === 'y') && appOwnsUndo(e)) return run(() => void (key === 'y' || e.shiftKey ? redo() : undo()))
  if (layerOpen()) return
  const field = FIELDS[Number(e.key) - 1]
  if (field) return run(() => goToArea(field.field))
  if (e.key === ',') return run(() => goToArea('settings'))
  if (key === 'i') return run(() => openInspector(s.field))
  if (key === 'b') return run(() => useUi.setState({ sidebarWide: !s.sidebarWide }))
  if (key === 'p') return run(() => { goToArea('studio'); click('[data-character-select]') })
  if (key === 'f') return run(() => { if (s.field !== 'gallery') goToArea('characters'); focus('[data-search]') })
  if (e.key === 'Enter' && s.field === 'studio') return run(() => void generate())
}

export function useShortcuts(): void {
  useEffect(() => {
    const menu = (e: Event) => { if (!(e.target as Element).closest('input,textarea')) e.preventDefault() }
    // A file dropped outside a target must not navigate the window to that file.
    const drop = (e: DragEvent) => { if (!e.defaultPrevented) { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'none' } }
    const wheel = (e: WheelEvent) => { if (e.ctrlKey) e.preventDefault() }
    addEventListener('keydown', press)
    addEventListener('dragover', drop)
    addEventListener('drop', drop)
    addEventListener('wheel', wheel, { passive: false })
    document.addEventListener('contextmenu', menu)
    return () => {
      removeEventListener('keydown', press)
      removeEventListener('dragover', drop)
      removeEventListener('drop', drop)
      removeEventListener('wheel', wheel)
      document.removeEventListener('contextmenu', menu)
    }
  }, [])
}
