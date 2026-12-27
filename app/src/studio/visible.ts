// The image Studio shows and the order of jobs in the strip.
import { useMemo } from 'react'
import type { JobDetail, JobSummary } from '../api/types'
import { isMine, studioJob, useJobs } from '../state/jobs'
import { useStudio } from '../state/studio'
import { itemFromJob, type ImageItem } from '../image/item'

/** The running job first, then unfinished ones waiting in the queue, then finished ones from new to old. */
export function useStripJobs(): JobSummary[] {
  const who = useStudio((s) => s.who)
  const queue = useJobs((s) => s.queue)
  const summaries = useJobs((s) => s.summaries)
  const ids = useJobs((s) => s.pages[who]?.ids)
  return useMemo(() => {
    const available = (i: JobSummary) => studioJob(i) && (who === 'all' || (who === 'user') === isMine(i))
    const running = [queue.running, ...queue.queued.filter((i) => i.completed > 0)].filter((i): i is JobSummary => !!i && available(i))
    const history = (ids ?? []).flatMap((id) => summaries[id] ?? []).filter((i) => i.completed > 0 && !running.some((s) => s.id === i.id))
    return [...running, ...history]
  }, [who, queue, summaries, ids])
}

export const jobImages = (a: JobDetail | undefined): ImageItem[] => a ? a.items.filter((o) => o.image).map((o) => itemFromJob(a, o)) : []

export interface Visible { item?: ImageItem; job?: JobSummary; live: boolean }

/** While live, the last finished image of the running job; with no selection, the newest image in the strip. */
export function useVisible(jobs: JobSummary[]): Visible {
  const selected = useStudio((s) => s.selected)
  const running = useJobs((s) => s.queue.running)
  const live = useStudio((s) => s.live) && !!running && studioJob(running)
  const job_id = live ? running.id : selected?.job_id ?? jobs.find((i) => i.status !== 'running')?.id
  const detail = useJobs((s) => job_id ? s.details[job_id] : undefined)
  return useMemo(() => {
    if (!detail) return { live, job: live ? running : undefined }
    const o = live ? detail.items.findLast((x) => x.image) : (detail.items.find((x) => x.image && x.no === selected?.no) ?? detail.items.find((x) => x.image))
    return { item: o && itemFromJob(detail, o), job: detail, live }
  }, [detail, live, running, selected])
}
