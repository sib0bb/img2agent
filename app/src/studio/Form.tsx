// Left column of Studio: character, scene prompt, settings summary, generate.
import { useRef, useState, type DragEvent, type RefObject } from 'react'
import { AlertTriangle, ChevronDown, Eye, RotateCcw, SlidersHorizontal, X } from 'lucide-react'
import type { Character, Variant } from '../api/types'
import { openInspector } from '../state/ui'
import { isMine, generateMissing, studioJob, useJobs } from '../state/jobs'
import { repairFiles } from '../state/characters'
import { selectCharacter, customCount, putPrompt, totalImages, generate, useStudio } from '../state/studio'
import { characterMenu } from '../characters/operations'
import { sizeText, cx, number } from '../shared/format'
import { Counted, LinkButton, Button } from '../shared/Controls'
import { CharacterPicker, VariantMenu } from '../shared/CharacterPicker'
import { takeAnchor, openMenu, type Anchor } from '../shared/Layer'
import { focusPrompt } from '../shared/focus'
import { PromptField } from '../shared/PromptField'
import { PlanPopover } from './PlanPopover'
import { promptFromFiles } from './promptFile'
import { t, tn } from '../i18n'

function CharacterRow({ k, variant }: { k: Character; variant: Variant }) {
  const extras = useStudio((s) => s.extras.length)
  const [anchor, setAnchor] = useState<Anchor>()
  return (
    <div className="card-character">
      <div>
        <button type="button" data-character-select className="character-select" aria-label={t('Character: {name}. Change', { name: k.name })} onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))} onContextMenu={(e) => openMenu(e, characterMenu(k))}>
          <b>{k.name}</b><small>{k.series}</small><ChevronDown size={14} />
        </button>
        <VariantMenu character={k} onSelect={(id) => { selectCharacter(k.id, id); focusPrompt() }} />
      </div>
      {variant.problems.length > 0 && <p className="row-warning"><AlertTriangle size={14} /><span>{t('LoRA or model file not found')}</span>{variant.problems.some((s) => s.suggestion) && <LinkButton onClick={() => void repairFiles([variant.id])}>{t('Repair')}</LinkButton>}</p>}
      {extras > 0 && <LinkButton onClick={() => openInspector('studio', true)}>{tn(extras, '{n} more character with the same prompt', '{n} more characters with the same prompt')}</LinkButton>}
      {anchor && <CharacterPicker anchor={anchor} selected={[variant.id]} onSelect={(x, s) => { selectCharacter(x.id, s.id); focusPrompt() }} onClose={() => setAnchor(undefined)} />}
    </div>
  )
}

function PromptBox({ box }: { box: RefObject<HTMLTextAreaElement | null> }) {
  const prompt = useStudio((s) => s.prompt)
  const rows = useStudio((s) => s.rows)
  const [over, setOver] = useState(false)
  const drop = (e: DragEvent) => {
    setOver(false)
    if (!e.dataTransfer.files.length) return
    e.preventDefault()
    e.stopPropagation()
    void promptFromFiles([...e.dataTransfer.files], box.current!)
  }
  return (
    <div className={cx('prompt-box', over && 'over')} onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); e.stopPropagation(); setOver(true) } }} onDragLeave={() => setOver(false)} onDropCapture={drop}>
      <PromptField fieldRef={box} data-prompt="" className="prompt" aria-label={t('Scene prompt')} value={prompt} onChange={(v) => useStudio.setState({ prompt: v })}
        placeholder={rows ? t('One scene per line') : t('Describe the scene: pose, expression, place')} />
    </div>
  )
}

function Summary({ variant }: { variant: Variant }) {
  const s = useStudio()
  const n = customCount(s)
  const [plan, setPlan] = useState<Anchor>()
  return (
    <div className="summary-row">
      <button type="button" className={cx('summary', n > 0 && 'changed')} onClick={() => openInspector('studio')} data-hint={t('Settings for this generation')} data-shortcut="Ctrl I">
        <SlidersHorizontal size={15} /><span>{[sizeText(s.custom.width ?? variant.width, s.custom.height ?? variant.height), t('{n} steps', { n: s.custom.steps ?? variant.steps ?? '?' }), `CFG ${number(s.custom.cfg ?? variant.cfg ?? 0)}`].filter(Boolean).join(', ')}</span>{n > 0 && <em>{n}</em>}
      </button>
      <Button icon={Eye} hint={t('Preview before generating')} active={!!plan} onClick={(e) => setPlan(plan ? undefined : takeAnchor(e))} />
      {plan && <PlanPopover anchor={plan} onClose={() => setPlan(undefined)} />}
    </div>
  )
}

function GenerateRow() {
  const count = useStudio((s) => s.count)
  const total = useStudio(totalImages)
  const sending = useStudio((s) => s.sending)
  const busy = useJobs((s) => !!s.queue.running)
  return (
    <div className="generate-row">
      <Counted value={count} onChange={(v) => useStudio.setState({ count: v })} />
      <Button kind="main" className="generate" disabled={sending} hint="" shortcut="Ctrl Enter" onClick={() => void generate()}>{busy ? t('Add to queue') : t('Generate')}{total > 1 && <em>{total}</em>}</Button>
    </div>
  )
}

function LastPrompts({ box }: { box: RefObject<HTMLTextAreaElement | null> }) {
  const last = useStudio((s) => s.lastPrompts)
  const now = useStudio((s) => s.prompt.trim())
  const list = last.filter((p) => p.text.trim() !== now).slice(0, 8)
  return (
    <div className="last-prompts">
      {list.length > 0 && <h4>{t('Recent prompts')}</h4>}
      {list.map((p) => <button key={p.text} type="button" title={p.text} onClick={() => { putPrompt(p.text, p.rows); box.current?.focus() }}><span>{p.text}</span></button>)}
    </div>
  )
}

/** The last unfinished job. Once dismissed it does not come back for that job. */
function MissingCard() {
  const hidden = useStudio((s) => s.hiddenMissing)
  const job = useJobs((s) => {
    const pending = s.queue.queued.find((i) => i.status === 'paused' && studioJob(i))
    const last = s.pages.all?.ids.map((id) => s.summaries[id]).find((i) => i && isMine(i) && studioJob(i))
    return pending ?? (last && last.missing > 0 && !s.queue.queued.some((i) => i.id === last.id) && s.queue.running?.id !== last.id ? last : undefined)
  })
  if (!job || job.id === hidden) return null
  const stepped = job.status === 'paused'
  return (
    <div className="missing-card">
      <span title={job.message}><b>{job.title}</b>{stepped ? tn(job.missing, '{n} image paused', '{n} images paused') : tn(job.missing, '{n} image missing', '{n} images missing')}</span>
      <Button icon={RotateCcw} onClick={() => void generateMissing(job.id)}>{stepped ? t('Resume') : t('Generate missing')}</Button>
      <Button icon={X} hint={t('Hide')} onClick={() => useStudio.setState({ hiddenMissing: job.id })} />
    </div>
  )
}

export function Form({ character, variant }: { character: Character; variant: Variant }) {
  const box = useRef<HTMLTextAreaElement>(null)
  return (
    <aside className="form">
      <CharacterRow k={character} variant={variant} /><PromptBox box={box} /><Summary variant={variant} /><GenerateRow /><LastPrompts box={box} /><MissingCard />
    </aside>
  )
}
