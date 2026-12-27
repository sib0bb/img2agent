// Layout of jobs in the horizontal strip. Only visible images are drawn, even for jobs with hundreds of them.
import type { JobDetail, JobSummary } from '../api/types'
import { itemFromJob, type ImageItem } from './item'

export interface StripItem { x: number; w: number; item?: ImageItem; no: number; waiting: boolean; running: boolean }
export interface StripJob { job: JobSummary; x: number; w: number; items: StripItem[]; missing: number }

const GAP = 7
const JOB_GAP = 20
const MISSING_WIDTH = 62
const MIN_JOB = 110
/** Keeps the frame of a selected first image from being cut */
const LEAD_MARGIN = 18
const DEFAULT_RATIO = 832 / 1216

/** A job without details gets its width from its image count. Images not generated yet only show in a running job. */
export function stripLayout(jobs: JobSummary[], details: Record<string, JobDetail>, size: number): StripJob[] {
  let x = LEAD_MARGIN
  return jobs.map((job) => {
    const a = details[job.id]
    const running = job.status === 'running'
    let inner = 0
    const items: StripItem[] = []
    const add = (w: number, o: Omit<StripItem, 'x' | 'w'>) => { items.push({ x: inner, w, ...o }); inner += w + GAP }
    if (a) {
      for (const o of a.items) {
        if (!o.image && !(running && o.status !== 'error')) continue
        const item = itemFromJob(a, o)
        add(Math.round(size * item.width / item.height), { item: o.image ? item : undefined, no: o.no, waiting: !o.image, running: o.status === 'running' })
      }
    } else {
      for (let n = 1; n <= (running ? job.total : job.completed); n++) add(Math.round(size * DEFAULT_RATIO), { no: n, waiting: true, running: false })
    }
    const missing = job.status === 'running' || job.status === 'queued' ? 0 : job.missing
    const w = Math.max(MIN_JOB, inner + (missing ? MISSING_WIDTH : -GAP))
    const result = { job, x, w, items, missing }
    x += w + JOB_GAP
    return result
  })
}

export const stripWidth = (y: StripJob[]) => y.length ? y[y.length - 1].x + y[y.length - 1].w + LEAD_MARGIN : 0

/** Jobs and images that touch the pixel range [from, to]. */
export function visibleStrip(layout: StripJob[], press: number, last: number): StripJob[] {
  return layout.filter((i) => i.x < last && i.x + i.w > press)
    .map((i) => ({ ...i, items: i.items.filter((o) => i.x + o.x < last && i.x + o.x + o.w > press) }))
}
