// State of the engine and ComfyUI, settings, option lists.
import { create } from 'zustand'
import { api } from '../api/client'
import type { EngineStatus } from '../api/shell'
import type { Settings, ComfyStatus, Status, Training, Options } from '../api/types'
import { notify, attempt, notifyError } from './notification'
import { t } from '../i18n'

interface EngineStore {
  engine: EngineStatus
  closing: boolean
  status?: Status
  comfy: ComfyStatus
  settings?: Settings
  options: Options
  trainings: Training[]
}

let comfyEvents = 0
export function comfyChanged(comfy: ComfyStatus): void {
  comfyEvents++
  useEngine.setState({ comfy })
}

export const useEngine = create<EngineStore>()(() => ({
  engine: { status: 'starting' }, closing: false,
  comfy: { status: 'unknown', message: '', address: '', gpu: '' },
  options: { models: {}, samplers: [], schedulers: [], current: false },
  trainings: [],
}))

/** Files repaired on start are announced once; they stay listed in Settings > Backup. */
const told = new Set<string>()
export async function readStatus(): Promise<void> {
  const event = comfyEvents
  const status = await attempt(() => api('GET /status'))
  if (!status) return
  // An event that arrives during the request is newer than the reply: an old "looking" must not replace a new "connected".
  useEngine.setState(event === comfyEvents ? { status, comfy: status.comfy } : { status })
  const fresh = (status.warnings ?? []).filter((u) => !told.has(u))
  fresh.forEach((u) => told.add(u))
  if (status.news && !told.has(status.news)) { told.add(status.news); notify(status.news) }
  if (fresh.length) notify(fresh[0], { hint: fresh.slice(1).join(' '), error: true })
}
export async function readSettings(): Promise<void> {
  const settings = await attempt(() => api('GET /settings'))
  if (settings) useEngine.setState({ settings })
}
export async function readOptions(): Promise<void> {
  const options = await attempt(() => api('GET /options'))
  if (options) useEngine.setState({ options })
}
/** Only trainings whose files are in the folder now. */
export async function readTrainings(): Promise<void> {
  const e = await attempt(() => api('GET /epoch'))
  if (e) useEngine.setState({ trainings: e.trainings.filter((x) => x.in_folder) })
}

/** Throws, so that the caller can show the error next to the field. */
export async function writeSetting(changed: Partial<Settings>): Promise<void> {
  useEngine.setState({ settings: await api('PATCH /settings', { body: changed }) })
}

export async function startComfy(): Promise<void> {
  useEngine.setState((s) => ({ comfy: { ...s.comfy, status: 'starting' } }))
  try {
    const comfy = await api('POST /comfy/start')
    useEngine.setState({ comfy })
    if (comfy.status !== 'open') notify(t('ComfyUI could not be started.'), { hint: comfy.message, error: true })
  } catch (error) {
    notifyError(error)
    void readStatus()
  }
}

/** After "job_running", calling again with force is the user's decision. */
export async function restartComfy(force: boolean): Promise<'ok' | 'job_running' | 'error'> {
  try {
    useEngine.setState({ comfy: await api('POST /comfy/restart', { body: { force } }) })
    return 'ok'
  } catch (error) {
    if ((error as { code?: string }).code === 'job_running') return 'job_running'
    notifyError(error)
    return 'error'
  }
}
