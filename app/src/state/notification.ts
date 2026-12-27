// All messages appear in one place, the title bar.
import { create } from 'zustand'
import { ApiError } from '../api/client'
import { t } from '../i18n'

export interface Message {
  no: number
  text: string
  hint?: string
  error?: boolean
  action?: { name: string; run: () => void }
}

const DURATION_MS = 5000
const ACTION_DURATION_MS = 9000
let no = 0
let timer: ReturnType<typeof setTimeout> | undefined

export const useNotification = create<{ message?: Message }>()(() => ({}))

/** Information goes away by itself; an error stays until it is closed or replaced. */
export function notify(text: string, extra: Omit<Message, 'no' | 'text'> = {}): void {
  clearTimeout(timer)
  const message = { no: ++no, text, ...extra }
  useNotification.setState({ message })
  if (!extra.error) timer = setTimeout(() => closeMessage(message.no), extra.action ? ACTION_DURATION_MS : DURATION_MS)
}

export function closeMessage(which?: number): void {
  useNotification.setState((s) => which === undefined || s.message?.no === which ? { message: undefined } : s)
}

export function notifyError(error: unknown): void {
  if (error instanceof DOMException && error.name === 'AbortError') return
  if (error instanceof ApiError) notify(error.message, { hint: error.hint, error: true })
  else { console.error(error); notify(t('Something went wrong.'), { hint: error instanceof Error ? error.message : '', error: true }) }
}

/** Runs the job; shows the error as a message and returns undefined. */
export async function attempt<T>(job: () => Promise<T>): Promise<T | undefined> {
  try { return await job() } catch (error) { notifyError(error); return undefined }
}
