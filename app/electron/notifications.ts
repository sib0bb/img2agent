// Windows notifications and taskbar progress. In the main process because the window sleeps while hidden.
import type { JobSummary, EventMessage } from '../src/api/types'
import { t, tn } from '../src/i18n'

const PROGRESS_INTERVAL_MS = 1000

export interface Notice { title: string; text: string }

export const llmName = (source: string) => source.startsWith('llm:') ? source.slice(4) : ''

/** Is the new state worth a notification? Not for a job the user stopped. */
export function jobNotification(before: JobSummary['status'] | undefined, job: JobSummary): Notice | undefined {
  if (before === job.status) return undefined
  const who = llmName(job.source)
  const name = who ? `${job.title} (${who})` : job.title
  if (job.status === 'awaiting_approval') return { title: t('{agent} is waiting for your approval', { agent: who || t('Agent') }), text: tn(job.total, '{title}, {n} image', '{title}, {n} images', { title: job.title }) }
  if (before !== 'running') return undefined
  if (job.status === 'finished') return { title: name, text: [tn(job.completed, '{n} image ready', '{n} images ready'), job.failed ? t('{n} failed', { n: job.failed }) : ''].filter(Boolean).join(', ') }
  if (job.status === 'paused') return { title: t('{name} paused', { name }), text: job.message }
  if (job.status === 'stopped' && job.failed) return { title: t('{name} did not finish', { name }), text: job.message }
  return undefined
}

export class JobWatcher {
  private statuses = new Map<string, JobSummary['status']>()
  private running: JobSummary | undefined
  private step = 0
  private lastSend = 0

  constructor(private readonly notify: (b: Notice) => void, private readonly progress: (ratio: number) => void) {}

  get runningId(): string { return this.running?.id ?? '' }

  /** The engine reconnected: the result of the old job will not come from this stream. */
  reset(running: JobSummary | undefined): void {
    this.running = running
    if (running) this.statuses.set(running.id, running.status)
    this.send(true)
  }

  event(o: EventMessage): void {
    if (o.kind === 'progress' && o.data.job_id === this.running?.id) {
      this.step = o.data.max ? o.data.value / o.data.max : 0
      this.send(false)
    }
    if (o.kind !== 'job') return
    const job = o.data
    const news = jobNotification(this.statuses.get(job.id), job)
    this.statuses.set(job.id, job.status)
    if (job.status === 'running') {
      this.running = job
      this.step = 0
      this.send(false)
    } else if (this.running?.id === job.id) {
      this.running = undefined
      this.send(true)
    }
    if (news) this.notify(news)
  }

  private send(now: boolean): void {
    const time = Date.now()
    if (!now && time - this.lastSend < PROGRESS_INTERVAL_MS) return
    this.lastSend = time
    this.progress(this.running ? Math.min(1, (this.running.completed + this.step) / Math.max(1, this.running.total)) : -1)
  }
}
