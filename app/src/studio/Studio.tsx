import { useEffect, useMemo, useState } from 'react'
import { Square } from 'lucide-react'
import type { JobSummary } from '../api/types'
import { goToSetting, useUi } from '../state/ui'
import { readDetail, stopJob, useJobs } from '../state/jobs'
import { activeVariant, useCharacters } from '../state/characters'
import { selectImage, selectedCharacter, useStudio } from '../state/studio'
import { imageMenu, ImageActions } from '../image/Actions'
import { Viewer, type Location } from '../image/Viewer'
import { isWriting } from '../shell/shortcuts'
import { sizeText } from '../shared/format'
import { LinkButton, Button } from '../shared/Controls'
import { layerOpen, openMenu } from '../shared/Layer'
import { paste } from './dropped'
import { StudioInspector } from './Inspector'
import { Form } from './Form'
import { jobImages, useVisible, useStripJobs } from './visible'
import { Scene } from './Scene'
import { Strip } from './Strip'
import { useChecklist } from '../state/setup'
import { t } from '../i18n'

function StopButton({ job }: { job: JobSummary }) {
  const waiting = useJobs((s) => s.stopping.includes(job.id))
  return <Button icon={Square} hint={waiting ? t('Discards the current image') : ''} shortcut="Ctrl ." onClick={() => void stopJob(job)}>{waiting ? t('Stop now') : t('Stop')}</Button>
}

/** Rows are jobs, columns are the images of a job. */
function StudioViewer({ jobs, fullScreen, onClose }: { jobs: JobSummary[]; fullScreen: boolean; onClose: () => void }) {
  const selected = useStudio((s) => s.selected)
  const details = useJobs((s) => s.details)
  const tiles = useMemo(() => jobs.map((i) => jobImages(details[i.id])), [jobs, details])
  const row = Math.max(0, jobs.findIndex((i) => i.id === selected?.job_id))
  const column = Math.max(0, tiles[row]?.findIndex((o) => o.key === `${selected?.job_id}/${selected?.no}`) ?? 0)
  const location = { row, column }
  // Preload the jobs above and below.
  useEffect(() => { for (const d of [1, 2, -1]) { const i = jobs[row + d]; if (i) void readDetail(i.id) } }, [jobs, row])
  const take = (k: Location) => tiles[k.row]?.[k.column]
  const neighbor = (k: Location, dRow: number, dColumn: number): Location | undefined => {
    const y = dRow ? { row: k.row + dRow, column: 0 } : { row: k.row, column: k.column + dColumn }
    return take(y) ? y : undefined
  }
  const item = take(location)
  const job = jobs[row]
  const name = (k: Location) => { const i = jobs[k.row]; return i ? `${i.title}, ${k.column + 1}/${tiles[k.row].length}` : '' }
  return (
    <Viewer location={location} take={take} neighbor={neighbor} name={name} fullScreen={fullScreen} onClose={onClose}
      onLocation={(k) => { const o = take(k); if (o) selectImage(o.job_id!, Number(o.key.split('/').pop())) }}
      title={job && <><b>{name(location)}</b><span title={item?.prompt}>{item?.prompt}</span></>} onMenu={(e, o) => openMenu(e, imageMenu(o, onClose))}
      actions={item ? <ImageActions item={item} close={onClose} /> : <span />} right={item && <span>{[item.seed !== null && t('Seed {seed}', { seed: item.seed }), sizeText(item.width, item.height)].filter(Boolean).join(', ')}</span>} />
  )
}

export function Studio() {
  const list = useCharacters((s) => s.list)
  const currentVariant = useCharacters((s) => s.currentVariant)
  const characterId = useStudio((s) => s.characterId)
  const inspector = useUi((s) => !!s.inspector.studio)
  const character = useMemo(() => selectedCharacter(characterId), [characterId, list]) // eslint-disable-line react-hooks/exhaustive-deps
  const variant = character && activeVariant(character, currentVariant)
  const jobs = useStripJobs()
  const visible = useVisible(jobs)
  const loaded = useJobs((s) => !!s.pages[useStudio.getState().who])
  const [large, setLarge] = useState<{ fullScreen: boolean }>()
  const { item, job, live } = visible
  const checklist = useChecklist()
  // Before the first character only the checklist is shown.
  const first = checklist && !list?.length && loaded && !jobs.length && !live

  function enlarge(fullScreen = false, which = item) {
    if (!which) return
    selectImage(which.job_id!, Number(which.key.split('/').pop()))
    setLarge({ fullScreen })
  }
  useEffect(() => {
    /** Left and right: previous and next image in the strip. */
    const goTo = (direction: number) => {
      const all = jobs.flatMap((i) => jobImages(useJobs.getState().details[i.id]))
      const o = all[all.findIndex((x) => x.key === item?.key) + direction]
      if (o) selectImage(o.job_id!, Number(o.key.split('/').pop()))
    }
    const press = (e: KeyboardEvent) => {
      if (large || layerOpen() || isWriting(e) || e.ctrlKey || e.altKey) return
      const target = e.target as HTMLElement
      if (e.key === 'F11' || (e.key === ' ' && !target.closest('button:not(.small),[role=radio],[role=switch]'))) { if (item && !live) { e.preventDefault(); enlarge(e.key === 'F11') } }
      if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !target.closest('[role=radiogroup],input')) { e.preventDefault(); goTo(e.key === 'ArrowLeft' ? -1 : 1) }
    }
    addEventListener('keydown', press)
    return () => removeEventListener('keydown', press)
  })
  useEffect(() => {
    const f = (e: ClipboardEvent) => { if (!e.defaultPrevented && !layerOpen() && !useUi.getState().viewer) paste(e) }
    addEventListener('paste', f)
    return () => removeEventListener('paste', f)
  }, [])

  return (
    <div className="body">
      <div className="content studio">
        {character && variant ? <Form character={character} variant={variant} /> : !first && <aside className="form">{list && <p className="empty">{t('No characters yet. Add one on the Characters screen.')} <LinkButton onClick={() => goToSetting('backup')}>{t('Restore from a backup')}</LinkButton></p>}</aside>}
        <main>
          <Scene visible={visible} loading={!loaded || (!!jobs.length && !item && !live)} checklist={checklist} onOpen={() => enlarge()} />
          {!first && <div className="scene-footer">{live && job ? <StopButton job={job} /> : item && <ImageActions key={item.key} item={item} />}</div>}
          {!first && <Strip jobs={jobs} selected={live ? undefined : item?.key} onOpen={(o) => enlarge(false, o)} />}
        </main>
      </div>
      {inspector && <aside className="inspector"><StudioInspector character={character} variant={variant} item={live ? undefined : item} /></aside>}
      {large && <StudioViewer jobs={jobs} fullScreen={large.fullScreen} onClose={() => setLarge(undefined)} />}
    </div>
  )
}
