// LoRA epoch test: Setup, Generate, Review, Decide. One page per step, no nested windows.
import { useEffect } from 'react'
import { ArrowRight, Check, ChevronDown, EyeOff, Eye, Maximize2, Play, Shuffle, Square, X } from 'lucide-react'
import type { EpochProject } from '../api/types'
import { generateMissing, stopJob, llmName, removeQueue, useJobs } from '../state/jobs'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { durationText } from '../shared/format'
import { Switch, LinkButton, Button } from '../shared/Controls'
import { openMenu } from '../shared/Layer'
import { openTraining, readProject, projectGrid, writeProject, generateGrid, useLab } from './state'
import { Setup } from './Setup'
import { Decision } from './Decision'
import { openBlind } from './Blind'
import { GridField, useTiles } from './GridField'
import { CleanupRow } from './Cleanup'

const STEPS = [t('Setup'), t('Generate'), t('Review'), t('Decide')]

export const toGenerate = (t: EpochProject['grid']['counts']) => t.missing + t.old + t.faulty
/** The grid's unfinished job and its state */
export function useGridJob(id: string) {
  return useJobs((s) => s.queue.running?.grid === id ? s.queue.running : s.queue.queued.find((i) => i.grid === id))
}

/** reviewable: with nothing missing, problem cells do not block the review; their button is on the fairness line. */
export function GenerateButton({ id, counts, whenOk, reviewable }: { id: string; counts: EpochProject['grid']['counts']; whenOk: React.ReactNode; reviewable?: boolean }) {
  const job = useGridJob(id)
  const stopping = useJobs((s) => !!job && s.stopping.includes(job.id))
  if (job?.status === 'running') return <Button icon={Square} hint={stopping ? t('Also cancels the current image') : ''} shortcut="Ctrl ." onClick={() => void stopJob(job)}>{stopping ? t('Stop now') : t('Stop')}</Button>
  if (job?.status === 'queued') return <Button icon={X} hint={t('Remove from the queue')} onClick={() => void removeQueue([job.id])}>{t('Queued')}</Button>
  if (job?.status === 'paused') return <Button kind="main" icon={Play} hint={job.message} onClick={() => void generateMissing(job.id)}>{t('Continue ({n} left)', { n: job.missing })}</Button>
  const n = toGenerate(counts)
  return n && !(reviewable && !counts.missing) ? <Button kind="main" icon={Play} onClick={() => void generateGrid(id)}>{tn(n, 'Generate {n} image', 'Generate {n} images')}</Button> : <>{whenOk}</>
}

export function LockSwitch({ p }: { p: EpochProject }) {
  const pending = useJobs((s) => s.queue.queued).filter((i) => i.held)
  const who = [...new Set(pending.map((i) => llmName(i.source)).filter(Boolean))].join(', ')
  return (
    <div className="lock">
      <span>{t('Hold other jobs until the test finishes')}
        {pending.length > 0 && <small role="status">{who ? tn(pending.length, '{n} job is waiting ({who}) and starts after the test', '{n} jobs are waiting ({who}) and start after the test', { who }) : tn(pending.length, '{n} job is waiting and starts after the test', '{n} jobs are waiting and start after the test')}</small>}</span>
      <Switch label={t('Hold other jobs until the test finishes')} open={p.lock} onChange={(lock) => void writeProject(p.id, { lock })} />
    </div>
  )
}

function Grid({ p }: { p: EpochProject }) {
  const id = projectGrid(p.id)
  const g = useTiles(p.grid)!
  const eliminatedColumns = useLab((s) => s.eliminatedColumns)
  const { columns, rows, counts } = p.grid
  const eliminated = columns.filter((c) => c.status === 'eliminated').length
  const left = toGenerate(counts)
  const job = useGridJob(id)
  if (!columns.length || !rows.length) {
    return <div className="empty full-size"><p>{p.final ? t('Mark finalists for the final round') : t('Select epochs and prompts in Setup')}</p><Button onClick={() => void writeProject(p.id, p.final ? { final: false } : { step: 1 })}>{p.final ? t('Leave the final round') : t('Back to Setup')}</Button></div>
  }
  return (
    <div className="lab-main">
      <div className="lab-bar">
        {p.step === 2 && left > 0 && (job || counts.missing > 0)
          ? <><span className="dim">{tn(left, '{n} image left, about {time}', '{n} images left, about {time}', { time: durationText(counts.estimated_seconds) })}</span><span className="spacer" /><LockSwitch p={p} /></>
          : (
            <>
              <CleanupRow grid={p.grid} />{p.step !== 2 && counts.missing > 0 && <><span className="dim">{tn(counts.missing, '{n} image missing', '{n} images missing')}</span>{!job && <LinkButton onClick={() => void generateGrid(id)}>{t('Generate')}</LinkButton>}</>}<span className="spacer" />
              {p.final && <Button icon={X} onClick={() => void writeProject(p.id, { final: false })}>{t('Leave the final round')}</Button>}
              {eliminated > 0 && <Button icon={eliminatedColumns ? EyeOff : Eye} onClick={() => useLab.setState({ eliminatedColumns: !eliminatedColumns })}>{eliminatedColumns ? t('Hide eliminated') : t('Show eliminated ({n})', { n: eliminated })}</Button>}
            </>
          )}
      </div>
      <GridField g={g} onOpen={(row, column) => useLab.setState({ focus: { kind: 'review', grid: id, view: 'single', row, column: column || undefined, original: !column, fullScreen: false } })} />
    </div>
  )
}

export const openFocus = (grid: string) => useLab.setState({ focus: { kind: 'review', grid, view: 'grid', fullScreen: true } })

export function EpochTest() {
  const trainings = useEngine((s) => s.trainings)
  const selected = useLab((s) => s.training)
  const training = trainings.find((e) => e.id === selected) ?? trainings[0]
  const p = useLab((s) => training && s.projects[training.id])
  const id = training?.id
  // The project is read again when the folder changes (new epoch, renamed file).
  useEffect(() => { if (id) { void readProject(id); if (selected !== id) useLab.setState({ training: id }) } }, [id, training]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!training) return <NoTraining />
  if (!p) return <div className="empty full-size" />
  const { counts } = p.grid
  const ready = counts.ready + counts.old + counts.faulty > 0
  return (
    <div className="epoch">
      <header className="epoch-top">
        <button type="button" className="epoch-name" onClick={(e) => openMenu(e, trainings.map((x) => ({ name: x.name, icon: x.id === p.id ? Check : undefined, shortcut: x.new ? t('{n} new', { n: x.new }) : undefined, run: () => openTraining(x.id) })))}><b>{p.name}</b><ChevronDown size={14} /></button>
        <nav aria-label={t('Steps of the test')}>
          {STEPS.map((name, i) => <span key={name}>{i > 0 && <i />}<button type="button" aria-current={p.step === i + 1 ? 'step' : undefined} onClick={() => void writeProject(p.id, { step: i + 1 })}>{name}</button></span>)}
        </nav>
        <div className="epoch-right">
          {p.step === 2 && <GenerateButton id={p.grid.id} counts={counts} reviewable whenOk={counts.total > 0 && <Button kind="main" onClick={() => void writeProject(p.id, { step: 3 })}>{t('Review images')}<ArrowRight size={15} /></Button>} />}
          {p.step === 3 && ready && (
            <>
              <Button icon={Shuffle} onClick={() => openBlind(p.id)}>{p.blind ? t('Blind comparison ({done}/{total})', { done: p.blind_completed, total: p.blind_total }) : t('Blind comparison')}</Button>
              <Button kind="main" icon={Maximize2} hint={t('Review the images full screen')} shortcut="F11" onClick={() => openFocus(p.grid.id)}>{t('Focus')}</Button>
            </>
          )}
        </div>
      </header>
      {p.step === 1 ? <Setup key={p.id} p={p} /> : p.step === 4 ? <Decision key={p.id} p={p} /> : <Grid p={p} />}
    </div>
  )
}

function NoTraining() {
  const folder = useEngine((s) => s.settings?.training_folder)
  return <div className="empty full-size"><p>{t('No epoch files in the training folder')}</p>{folder && <small>{t('Looking in “{folder}” inside the LoRA folder. You can change this in Settings › Folders.', { folder })}</small>}</div>
}
