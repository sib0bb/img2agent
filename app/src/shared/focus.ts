// Where focus goes when a layer closes: the control that opened it, or the main field of the screen if that is gone or in the sidebar.
const ORIGINAL_FIELDS = '[data-prompt], [data-character-list], .page'
const REQUEST_DURATION_MS = 600
let request: { picker: string; moment: number } | undefined

const focus = (picker: string) => document.querySelector<HTMLElement>(picker)?.focus({ preventScroll: true })

/** Focus goes here after the closing layer, even if the screen changes meanwhile. */
export function requestFocus(picker: string): void {
  request = { picker, moment: Date.now() }
  requestAnimationFrame(() => { if (!document.querySelector('.layer')) focus(picker) })
}
export const focusPrompt = () => requestFocus('[data-prompt]')

export function restoreFocus(previous: HTMLElement | null): void {
  const target = request && Date.now() - request.moment < REQUEST_DURATION_MS ? request.picker : undefined
  if (target && document.querySelector(target)) { focus(target); return }
  if (document.activeElement && document.activeElement !== document.body) return
  if (previous?.isConnected && previous !== document.body && !previous.closest('.sidebar')) previous.focus({ preventScroll: true })
  else for (const picker of ORIGINAL_FIELDS.split(', ')) if (document.querySelector(picker)) { focus(picker); return }
}
