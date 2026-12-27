// Recent generations: a horizontal strip split by job. Only the visible part is drawn, and only visible jobs load their details.
import { useCallback, useEffect, useMemo, useState, type MouseEvent } from 'react'
import { Check, ChevronDown, Play } from 'lucide-react'
import type { JobSummary } from '../api/types'
import { readDetail, generateMissing, llmName, readPage, useJobs, type Who } from '../state/jobs'
import { selectImage, useStudio } from '../state/studio'
import { imageMenu } from '../image/Actions'
import { Thumb } from '../image/Thumb'
import type { ImageItem } from '../image/item'
import { visibleStrip, stripWidth, stripLayout } from '../image/strip'
import { cx, when } from '../shared/format'
import { Label } from '../shared/Controls'
import { useSize } from '../shared/hooks'
import { openMenu } from '../shared/Layer'
import { t } from '../i18n'

const MARGIN = 300
const SOURCES: Record<Who, string> = { all: t('All'), user: t('Mine'), llm: t('Agent') }

function parseNo(o: ImageItem): number { return Number(o.key.slice(o.key.lastIndexOf('/') + 1)) }

export function Strip({ jobs, selected, onOpen }: { jobs: JobSummary[]; selected?: string; onOpen: (o: ImageItem) => void }) {
  const who = useStudio((s) => s.who)
  const page = useJobs((s) => s.pages[who])
  const details = useJobs((s) => s.details)
  const [box, { w, h }] = useSize<HTMLDivElement>()
  const [scroll, setScroll] = useState(0)
  const size = Math.max(40, h - 48)
  const layout = useMemo(() => stripLayout(jobs, details, size), [jobs, details, size])
  const total = stripWidth(layout)
  const visible = visibleStrip(layout, scroll - MARGIN, scroll + w + MARGIN)
  const unread = visible.filter((i) => !details[i.job.id]).map((i) => i.job.id).join()

  useEffect(() => { if (!page) void readPage(who) }, [who, page])
  useEffect(() => { for (const id of unread.split(',').filter(Boolean)) void readDetail(id) }, [unread])
  const atEnd = !!page && !page.end && w > 0 && scroll + w * 2 > total
  useEffect(() => { if (atEnd) void readPage(who) }, [atEnd, who, page?.ids.length])
  const first = jobs[0]?.id
  useEffect(() => { box.current?.scrollTo({ left: 0 }) }, [first, who, box])
  // Keep the image reached with the arrow keys in view.
  useEffect(() => {
    const el = box.current
    const job = layout.find((i) => i.items.some((o) => o.item?.key === selected))
    const o = job?.items.find((x) => x.item?.key === selected)
    if (!el || !job || !o) return
    const x = job.x + o.x
    if (x < el.scrollLeft) el.scrollLeft = x - 40
    else if (x + o.w > el.scrollLeft + el.clientWidth - 40) el.scrollLeft = x + o.w - el.clientWidth + 60
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected])

  const select = useCallback((o: ImageItem) => selectImage(o.job_id!, parseNo(o)), [])
  const menu = useCallback((e: MouseEvent, o: ImageItem) => openMenu(e, imageMenu(o)), [])
  return (
    <div className="strip-box">
      <div className="strip" ref={box} aria-label={t('Recent generations')} onScroll={(e) => setScroll(e.currentTarget.scrollLeft)} onWheel={(e) => { if (!e.shiftKey && !e.deltaX) e.currentTarget.scrollLeft += e.deltaY }}>
        <div style={{ width: total, position: 'relative', height: '100%' }}>
          {visible.map(({ job, x, w: isW, items, missing }) => (
            <div key={job.id} className="strip-job" style={{ left: x, width: isW }}>
              <header title={job.first_prompt}><b>{job.title}</b><small>{job.status === 'running' ? t('Now') : when(job.finished ?? job.created)}</small><Label>{llmName(job.source)}</Label></header>
              {items.map((o) => o.item
                ? <Thumb key={o.no} item={o.item} selected={o.item.key === selected} sidebar={Math.max(size, o.w)} style={{ left: o.x, width: o.w, height: size }} onSelect={select} onOpen={onOpen} onMenu={menu} />
                : <button key={o.no} type="button" className={cx('small pending', o.running && 'running')} style={{ left: o.x, width: o.w, height: size }} aria-label={o.running ? t('Generating, watch live') : t('Waiting')}
                    onClick={() => useStudio.setState({ live: true, follow: [job.id] })} disabled={job.status !== 'running'} />)}
              {missing > 0 && <button type="button" className="missing-button" style={{ right: 0, height: size }} onClick={() => void generateMissing(job.id)} data-hint={job.status === 'paused' ? t('Resume') : t('Generate missing')}><Play size={14} /><span>{t('{n} missing', { n: missing })}</span></button>}
            </div>
          ))}
        </div>
        {page && !jobs.length && <p className="empty">{who === 'all' ? t('No images yet') : t('No images match this filter')}</p>}
      </div>
      <button type="button" className={cx('whose', who !== 'all' && 'active')} aria-label={t('Show images from: {who}', { who: SOURCES[who] })}
        onClick={(e) => openMenu(e, (Object.keys(SOURCES) as Who[]).map((k) => ({ name: SOURCES[k], icon: who === k ? Check : undefined, run: () => useStudio.setState({ who: k }) })))}>{SOURCES[who]}<ChevronDown size={13} /></button>
    </div>
  )
}
