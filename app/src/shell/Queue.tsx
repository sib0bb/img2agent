import { useEffect, useState, type DragEvent } from 'react'
import { ArrowDown, ArrowUp, Check, Layers, Play, Square, X } from 'lucide-react'
import { api } from '../api/client'
import type { JobSummary } from '../api/types'
import { goToArea, useUi } from '../state/ui'
import { attempt } from '../state/notification'
import { jobRatio, useProgress } from '../state/progress'
import { readDetail, noWait, generateMissing, stopJob, approveJob, llmName, removeQueue, reorder, resumeQueue, studioJob, useJobs } from '../state/jobs'
import { selectImage, useStudio } from '../state/studio'
import { openGrid } from '../lab/state'
import { cx, when, durationText } from '../shared/format'
import { LinkButton, Button, Label } from '../shared/Controls'
import { Popover } from '../shared/Layer'
import { t, tn } from '../i18n'

const PREVIOUS_COUNT = 8

// Only these two small parts render on every step.
function Bar({ job }: { job: JobSummary }) {
  const ratio = useProgress((s) => jobRatio(job, s.step))
  return <span className="bar"><i style={{ transform: `scaleX(${ratio})` }} /></span>
}
export function Step({ job }: { job: JobSummary }) {
  const step = useProgress((s) => s.step?.job_id === job.id ? t('step {n}/{total}', { n: s.step.value, total: s.step.max }) : '')
  const image = job.total > 1 ? t('Image {n}/{total}', { n: Math.min(job.completed + job.failed + 1, job.total), total: job.total }) : t('Generating')
  return <>{[image, step].filter(Boolean).join(', ')}</>
}
const Title = ({ job }: { job: JobSummary }) => <b><span>{job.title}</span><Label>{llmName(job.source)}</Label></b>

/** The card at the bottom of the sidebar: what is running and how many jobs wait. */
export function JobCard({ narrow }: { narrow: boolean }) {
  const { running, queued, paused } = useJobs((s) => s.queue)
  const open = useUi((s) => s.queueOpen)
  const approval = queued.filter((i) => i.status === 'awaiting_approval').length
  const pending = queued.length - approval
  const summary = running ? `${running.title}, ${running.completed}/${running.total}` : approval ? tn(approval, '{n} job needs your approval', '{n} jobs need your approval') : paused ? tn(paused, '{n} job paused', '{n} jobs paused') : pending ? tn(pending, '{n} job in the queue', '{n} jobs in the queue') : t('Queue is empty')
  return (
    <button type="button" data-job-card className={cx('job-card', narrow && 'narrow', running && 'busy', !!approval && 'approval', open && 'open')} aria-label={summary} aria-expanded={open}
      data-hint={narrow ? summary : undefined} data-shortcut={narrow ? 'Ctrl J' : undefined} onClick={() => useUi.setState({ queueOpen: !open })}>
      {narrow ? running ? <span className="job-card-count">{running.completed + 1}/{running.total}<Bar job={running} /></span> : <Layers size={17} strokeWidth={1.75} />
        : running ? (
          <span className="job-card-text"><Title job={running} />
            <small><span><Step job={running} /></span>{approval ? <span className="approval-text">{t('{n} to approve', { n: approval })}</span> : pending > 0 && <span>{t('{n} queued', { n: pending })}</span>}</small><Bar job={running} /></span>
        ) : <><Layers size={17} strokeWidth={1.75} /><span>{summary}</span></>}
    </button>
  )
}

export function QueueLayer() {
  if (!useUi((s) => s.queueOpen)) return null
  return <QueuePopover />
}

function showJob(job: JobSummary): void {
  useUi.setState({ queueOpen: false })
  if (!studioJob(job)) { void openGrid(job.grid); return }
  goToArea('studio')
  if (job.status === 'running') { useStudio.setState({ live: true, follow: [job.id] }); return }
  void readDetail(job.id).then((a) => {
    const first = a?.items.find((o) => o.image)
    if (first) { useStudio.setState({ who: 'all' }); selectImage(job.id, first.no) }
  })
}

function QueuePopover() {
  const { running, queued, paused, locked } = useJobs((s) => s.queue)
  const stopping = useJobs((s) => !!running && s.stopping.includes(running.id))
  const [previous, setPrevious] = useState<JobSummary[]>()
  const [dragged, setDragged] = useState<string>()
  const activeId = running?.id
  useEffect(() => { void attempt(() => api('GET /jobs', { query: { count: PREVIOUS_COUNT } })).then((l) => setPrevious(l ?? [])) }, [activeId, queued.length])
  const card = document.querySelector('[data-job-card]')?.getBoundingClientRect() ?? new DOMRect(12, innerHeight - 12, 0, 0)
  const ids = queued.map((i) => i.id)
  const move = (id: string, place: number) => { const left = ids.filter((x) => x !== id); left.splice(place, 0, id); void reorder(left) }
  const drop = (e: DragEvent, place: number) => { e.preventDefault(); if (dragged) move(dragged, place); setDragged(undefined) }
  return (
    <Popover anchor={{ x: card.x, y: card.y, w: card.width, h: card.height }} direction="top" width={400} onClose={() => useUi.setState({ queueOpen: false })} className="queue" name={t('Queue')}>
      {running ? (
        <div className="k-now">
          <button type="button" className="k-go" onClick={() => showJob(running)}><Title job={running} /><small><Step job={running} />{running.seconds_left !== null && `, ${t('about {time} left', { time: durationText(running.seconds_left) })}`}</small><Bar job={running} /></button>
          <Button icon={Square} onClick={() => void stopJob(running)} hint={stopping ? t('Discards the current image') : undefined}>{stopping ? t('Stop now') : t('Stop')}</Button>
        </div>
      ) : <p className="k-empty">{t('No job is running')}</p>}
      {queued.length > 0 && (
        <>
          <h4>{t('Up next')}<span>{paused > 0 && <LinkButton onClick={() => void resumeQueue()}>{t('Resume all')}</LinkButton>}<LinkButton onClick={() => void removeQueue(ids)}>{t('Clear queue')}</LinkButton></span></h4>
          {queued.map((job, i) => (
            <div key={job.id} className={cx('k-job', dragged === job.id && 'dragged')} draggable onDragStart={() => setDragged(job.id)} onDragEnd={() => setDragged(undefined)}
              onDragOver={(e) => e.preventDefault()} onDrop={(e) => drop(e, i)}>
              <span className="k-text" title={job.message || undefined}><Title job={job} /><small>{job.status === 'paused' ? job.message || t('Paused') : job.held ? t('Starts after the epoch test') : job.first_prompt || tn(job.total, '{n} image', '{n} images')}</small></span>
              {job.status === 'awaiting_approval'
                ? <><Button kind="main" icon={Check} onClick={() => void approveJob(job.id)}>{tn(job.total, 'Approve {n} image', 'Approve {n} images')}</Button><Button icon={X} hint={t('Reject')} onClick={() => void removeQueue([job.id])} /></>
                : (
                  <>
                    {job.status === 'paused' ? <Button icon={Play} onClick={() => void generateMissing(job.id)}>{t('Resume')}</Button> : <em>{job.missing}</em>}
                    {job.held && <Button icon={Play} hint={t('Do not wait for the test')} onClick={() => void noWait(job.id)} />}
                    <Button icon={ArrowUp} hint={t('Move up')} disabled={i === 0} onClick={() => move(job.id, i - 1)} />
                    <Button icon={ArrowDown} hint={t('Move down')} disabled={i === queued.length - 1} onClick={() => move(job.id, i + 1)} />
                    <Button icon={X} hint={t('Remove from queue')} onClick={() => void removeQueue([job.id])} />
                  </>
                )}
            </div>
          ))}
        </>
      )}
      {locked && <p className="k-empty">{t('No other job starts until the epoch test ends')}</p>}
      {!!previous?.length && (
        <>
          <h4>{t('Earlier')}</h4>
          {previous.map((job) => (
            <div key={job.id} className="k-job">
              <button type="button" className="k-go" title={job.message || undefined} onClick={() => showJob(job)}><span className="k-text"><Title job={job} /><small>{job.first_prompt || job.message}</small></span></button>
              {job.missing > 0 ? <Button icon={Play} onClick={() => void generateMissing(job.id)}>{t('Generate missing ({n})', { n: job.missing })}</Button> : <small>{when(job.finished ?? job.created)}</small>}
            </div>
          ))}
        </>
      )}
    </Popover>
  )
}
