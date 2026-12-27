// Only what changes every step: bar, step text and preview frame. Nothing else subscribes to it.
import { create } from 'zustand'
import { shell, type PreviewFrame } from '../api/shell'
import type { Events } from '../api/types'

interface Progress { job_id: string; no: number; value: number; max: number; node: string }
interface Frame { job_id: string; no: number; address: string }

export const useProgress = create<{ step?: Progress; frame?: Frame }>()(() => ({}))

export const stepEvent = (step: Events['progress']) => useProgress.setState({ step })

const watching = new Set<string>()

/** Each screen asks for previews under its own name; if none does, ComfyUI is not asked for them. The engine checks this when
 * an image starts, so it must be requested before the job begins. */
export function requestPreview(screen: string, open: boolean): void {
  const before = watching.size > 0
  if (open) watching.add(screen)
  else watching.delete(screen)
  if (watching.size > 0 !== before) shell.watch(!before)
}

export function frameArrived(k: PreviewFrame): void {
  const old = useProgress.getState().frame
  useProgress.setState({ frame: { job_id: k.job_id, no: k.no, address: URL.createObjectURL(new Blob([k.data], { type: k.kind })) } })
  // The old frame stays until the new one is decoded.
  if (old) setTimeout(() => URL.revokeObjectURL(old.address), 1000)
}

/** A new image started: the previous step and frame do not belong to it. */
export function resetStep(job_id: string, no: number): void {
  useProgress.setState((s) => s.step?.job_id === job_id && s.step.no === no ? s : { step: undefined })
}

/** Completed share of the running job. */
export const jobRatio = (job: { id: string; completed: number; failed: number; total: number }, step: Progress | undefined) =>
  Math.min(1, (job.completed + job.failed + (step?.job_id === job.id && step.max ? step.value / step.max : 0)) / Math.max(1, job.total))
