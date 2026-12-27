// Jobs and queue: events keep the summaries current; details are read only for jobs on screen.
import { create } from 'zustand'
import { api } from '../api/client'
import type { JobDetail, JobSummary, QueueStatus, Events } from '../api/types'
import { notify, attempt } from './notification'
import { t } from '../i18n'

export type Who = 'all' | 'user' | 'llm'
interface Page { ids: string[]; end: boolean }

interface JobStore {
  queue: QueueStatus
  summaries: Record<string, JobSummary>
  details: Record<string, JobDetail>
  /** The recent generations strip, per filter */
  pages: Partial<Record<Who, Page>>
  /** Jobs asked to stop that wait for the current image */
  stopping: string[]
}

/** Kinds shown in the strip and Studio; grids have their own screen. */
const STUDIO_KINDS = ['generation', 'variation', 'upscale']
const PAGE_SIZE = 30
export const studioJob = (job: Pick<JobSummary, 'kind'>) => STUDIO_KINDS.includes(job.kind)
export const isMine = (job: Pick<JobSummary, 'source'>) => job.source === 'user'
export const llmName = (source: string) => source.startsWith('llm:') ? source.slice(4) : ''
const matches = (job: JobSummary, who: Who) => who === 'all' || (who === 'user') === isMine(job)

const EMPTY_QUEUE: QueueStatus = { running: null, queued: [], paused: 0, locked: false }
export const useJobs = create<JobStore>()(() => ({ queue: EMPTY_QUEUE, summaries: {}, details: {}, pages: {}, stopping: [] }))

// --- Reading ---

let queueAsking: Promise<void> | undefined
let askAgain = false

/** One request for a burst of events: asks once more after the running request if needed. */
export function readQueue(): Promise<void> {
  if (queueAsking) { askAgain = true; return queueAsking }
  queueAsking = (async () => {
    do {
      askAgain = false
      const queue = await attempt(() => api('GET /queue'))
      if (queue) useJobs.setState({ queue })
    } while (askAgain)
  })().finally(() => { queueAsking = undefined })
  return queueAsking
}

const loading = new Set<string>()
/** Got an event while loading: the reply may be older than the event. */
const stale = new Set<string>()
export async function readDetail(id: string, refresh = false): Promise<JobDetail | undefined> {
  const known = useJobs.getState().details[id]
  if ((known && !refresh) || loading.has(id)) return known
  loading.add(id)
  try {
    const a = await attempt(() => api('GET /jobs/{job_id}', { path: { job_id: id } }))
    if (a) useJobs.setState((s) => ({ details: { ...s.details, [id]: a } }))
    return a
  } finally {
    loading.delete(id)
    if (stale.delete(id)) void readDetail(id, true)
  }
}

const running = new Set<Who>()
export async function readPage(who: Who): Promise<void> {
  const old = useJobs.getState().pages[who]
  if (running.has(who) || old?.end) return
  running.add(who)
  try {
    const last = old?.ids.at(-1)
    const incoming = await attempt(() => api('GET /jobs', {
      query: { count: PAGE_SIZE, kind: STUDIO_KINDS.join(), source: who === 'all' ? '' : who, before: last && useJobs.getState().summaries[last]?.created },
    }))
    if (!incoming) return
    useJobs.setState((s) => ({
      summaries: { ...s.summaries, ...Object.fromEntries(incoming.map((i) => [i.id, i])) },
      pages: { ...s.pages, [who]: { ids: [...new Set([...s.pages[who]?.ids ?? [], ...incoming.map((i) => i.id)])], end: incoming.length < PAGE_SIZE } },
    }))
  } finally { running.delete(who) }
}

/** The engine reconnected: known data may be stale. */
export function refreshJobs(): void {
  const open = Object.keys(useJobs.getState().pages) as Who[]
  useJobs.setState({ details: {}, pages: {}, stopping: [] })
  void readQueue()
  for (const who of open) void readPage(who)
}

// --- Events ---

export function jobEvent(job: JobSummary): void {
  useJobs.setState((s) => {
    const detail = s.details[job.id]
    const completed = job.status === 'finished' || job.status === 'stopped'
    const pages = { ...s.pages }
    if (completed && studioJob(job)) {
      for (const who of Object.keys(pages) as Who[]) {
        const { ids, end } = pages[who]!
        if (!matches(job, who) || ids.includes(job.id)) continue
        const place = ids.findIndex((i) => (s.summaries[i]?.created ?? 0) < job.created)
        pages[who] = { end, ids: place < 0 ? end ? [...ids, job.id] : ids : ids.toSpliced(place, 0, job.id) }
      }
    }
    const running = s.queue.running
    return {
      pages,
      summaries: { ...s.summaries, [job.id]: job },
      details: detail ? { ...s.details, [job.id]: { ...detail, ...job } } : s.details,
      stopping: job.status === 'running' ? s.stopping : s.stopping.filter((x) => x !== job.id),
      // Update the card at once; the full queue is read behind it.
      queue: job.status === 'running' ? { ...s.queue, running: job, queued: s.queue.queued.filter((x) => x.id !== job.id) }
        : running?.id === job.id ? { ...s.queue, running: null } : s.queue,
    }
  })
  void readQueue()
}

export function itemEvent(o: Events['item']): void {
  if (loading.has(o.job_id)) stale.add(o.job_id)
  useJobs.setState((s) => {
    const a = s.details[o.job_id]
    if (!a) return s
    const items = a.items.map((x) => x.no !== o.no ? x
      : { ...x, status: o.status, image: o.image ?? x.image, seed: o.seed ?? x.seed, duration: o.duration ?? x.duration, error: o.error ?? '' })
    return { details: { ...s.details, [o.job_id]: { ...a, items } } }
  })
}

export function favoriteEvent(o: Events['favorite']): void {
  useJobs.setState((s) => ({
    details: Object.fromEntries(Object.entries(s.details).map(([id, a]) => [id, a.items.some((x) => x.image === o.old)
      ? { ...a, items: a.items.map((x) => x.image === o.old ? { ...x, image: o.image } : x) } : a])),
  }))
}

// --- Control ---

/** The first press lets the current image finish. The second press, or the first on the last image, cuts it at once. */
export async function stopJob(job: JobSummary): Promise<void> {
  const now = job.status === 'running' && (useJobs.getState().stopping.includes(job.id) || job.total - job.completed - job.failed <= 1)
  if (job.status === 'running') useJobs.setState((s) => ({ stopping: [...new Set([...s.stopping, job.id])] }))
  const ok = await attempt(() => api('POST /jobs/{job_id}/stop', { path: { job_id: job.id }, body: { now } }))
  if (!ok) useJobs.setState((s) => ({ stopping: s.stopping.filter((x) => x !== job.id) }))
}

export async function stopRunning(): Promise<void> {
  const job = useJobs.getState().queue.running
  if (job) await stopJob(job)
}

export const generateMissing = (id: string) => attempt(async () => { await api('POST /jobs/{job_id}/resume', { path: { job_id: id } }) })
export const removeQueue = (ids: string[]) => attempt(() =>
  Promise.all(ids.map((id) => api('POST /jobs/{job_id}/stop', { path: { job_id: id }, body: { now: false } }))))
export const resumeQueue = () => attempt(() => api('POST /queue/resume'))
export const approveJob = (id: string) => attempt(() => api('POST /jobs/{job_id}/approve', { path: { job_id: id } }))
export const noWait = (id: string) => attempt(() => api('POST /jobs/{job_id}/free', { path: { job_id: id } }))

export async function reorder(ids: string[]): Promise<void> {
  useJobs.setState((s) => ({ queue: { ...s.queue, queued: ids.flatMap((id) => s.queue.queued.find((x) => x.id === id) ?? []) } }))
  const queue = await attempt(() => api('POST /queue/sort', { body: { ids } }))
  if (queue) useJobs.setState({ queue })
}

export function queueMessage(job: JobSummary): void {
  if (job.status === 'awaiting_approval') return
  notify(t('{title} added to the queue', { title: job.title }), { action: { name: t('Undo'), run: () => void removeQueue([job.id]) } })
}
