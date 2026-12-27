// Epoch test setup. Every change is remembered; the card on the right says how long it will take.
import { useEffect, useState, type ReactNode } from 'react'
import { AlertTriangle, ArrowRight, Check, Play, Plus, X } from 'lucide-react'
import { api } from '../api/client'
import type { DatasetFolder, EpochFile, EpochSetup, EpochProject, Reference } from '../api/types'
import { attempt } from '../state/notification'
import { findVariant, variantCharacter, fullTitle, useCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { Thumbnail } from '../image/Thumb'
import { sizeText, cx, fileName, number, durationText } from '../shared/format'
import { PRESET_SIZES } from '../shared/resolution'
import { Switch, LinkButton, Button, List, Row, Segmented } from '../shared/Controls'
import { useInstantText } from '../shared/hooks'
import { RecordStatus } from '../shared/CharacterField'
import { CharacterPicker } from '../shared/CharacterPicker'
import { takeAnchor, openMenu, type Anchor } from '../shared/Layer'
import { LoraPicker } from '../shared/LoraPicker'
import { PromptField } from '../shared/PromptField'
import { writeProject, generateGrid, readTestPrompts, useLab } from './state'
import { LockSwitch, toGenerate, useGridJob } from './EpochTest'
import { frameItem } from './view'
import { TestPromptWindow } from './TestPrompts'

const RANDOM_FRAME = 6
const FIRST_FRAME = 24
const MAX_STRENGTHS = 6

const change = <T,>(l: T[], x: T) => l.includes(x) ? l.filter((y) => y !== x) : [...l, x]

const randomFrames = (p: EpochProject) => p.dataset_frames.map((k) => [Math.random(), k.name] as const).sort((a, b) => a[0] - b[0]).slice(0, RANDOM_FRAME).map(([, name]) => name)

export function Selectable({ open, onClick, children, dot, hint, dim }: { open: boolean; onClick: () => void; children: ReactNode; dot?: boolean; hint?: string; dim?: boolean }) {
  return <button type="button" className={cx('selectable', open && 'selected', dim && 'struck')} aria-pressed={open} data-hint={hint} onClick={onClick}>{children}{dot && <i className="dot" aria-label={t('New')} />}</button>
}

const Chip = ({ children, remove, name }: { children: ReactNode; remove?: () => void; name: string }) =>
  <span className={cx('chip', !remove && 'single')}>{children}{remove && <button type="button" aria-label={t('Remove {name}', { name })} onClick={remove}><X size={13} /></button>}</span>

function Group({ name, description, open, onChange, children }: { name: string; description: string; open: boolean; onChange: (v: boolean) => void; children?: ReactNode }) {
  return <section><h3><span>{name}<small>{description}</small></span><Switch label={name} open={open} onChange={onChange} /></h3>{open && children}</section>
}

const epochName = (e: EpochFile) => e.epoch === null ? fileName(e.file).name : String(e.epoch)

function EpochSelection({ list, selected, eliminated, onChange }: { list: EpochFile[]; selected: string[]; eliminated?: Set<string>; onChange: (l: string[]) => void }) {
  return (
    <div className="chips">
      {list.map((e) => (
        <Selectable key={e.key} open={selected.includes(e.key)} dot={e.new} dim={eliminated?.has(e.key)} onClick={() => onChange(change(selected, e.key))}
          hint={e.gone ? t('The file is no longer in the folder; its earlier images are kept') : eliminated?.has(e.key) ? t('Eliminated, will not be generated') : e.file}>{epochName(e)}</Selectable>
      ))}
    </div>
  )
}

function StrengthField({ p, write }: { p: EpochProject; write: (k: EpochSetup) => void }) {
  const [text, setText] = useState('')
  function add() {
    const v = Number(text.trim().replace(',', '.'))
    if (text.trim() && v > 0 && v <= 2 && p.strengths.length < MAX_STRENGTHS) write({ strengths: [...new Set([...p.strengths, v])].sort((a, b) => a - b) })
    setText('')
  }
  return (
    <div className="chips at-right">
      {p.strengths.map((v) => <Chip key={v} name={number(v)} remove={p.strengths.length > 1 ? () => write({ strengths: p.strengths.filter((x) => x !== v) }) : undefined}>{number(v)}</Chip>)}
      <input className="field add-field" aria-label={t('Add a strength')} placeholder={t('Add')} value={text} onChange={(e) => setText(e.target.value)} onBlur={add} onKeyDown={(e) => e.key === 'Enter' && add()} />
    </div>
  )
}

function Frames({ p, write }: { p: EpochProject; write: (k: EpochSetup) => void }) {
  const [all, setAll] = useState(false)
  const [folders, setFolders] = useState<DatasetFolder[]>()
  useEffect(() => { void attempt(() => api('GET /dataset')).then(setFolders) }, [])
  const frames = p.dataset_frames
  const visible = all ? frames : frames.filter((k, i) => i < FIRST_FRAME || p.frames.includes(k.name))
  return (
    <>
      <div className="frames">
        {visible.map((k) => {
          const selected = p.frames.includes(k.name)
          const [width, height] = k.source
          return (
            <button key={k.name} type="button" className={cx(selected && 'selected')} aria-pressed={selected} aria-label={k.name} data-hint={k.caption} style={{ width: Math.round(92 * width / height) }} onClick={() => write({ frames: change(p.frames, k.name) })}>
              <Thumbnail item={frameItem(p.dataset, k.name, { width, height })} sidebar={140} />{selected && <i className="approval-mark"><Check size={12} strokeWidth={3} /></i>}
            </button>
          )
        })}
      </div>
      <div className="side-by-side">
        {p.frames.length > 0 && <LinkButton onClick={() => write({ frames: randomFrames(p) })}>{tn(Math.min(RANDOM_FRAME, frames.length), 'Pick {n} random image', 'Pick {n} random images')}</LinkButton>}
        {p.frames.length > 0 && <LinkButton onClick={() => write({ frames: [] })}>{t('Clear selection')}</LinkButton>}
        {frames.length > visible.length && <LinkButton onClick={() => setAll(true)}>{t('Show all ({n})', { n: frames.length })}</LinkButton>}
        <span className="spacer" />
        {folders && folders.length > 0 ? <List label={t('Dataset folder')} value={p.dataset} onChange={(dataset) => write({ dataset })} options={[...(p.dataset && folders.some((k) => k.path === p.dataset) ? [] : [['', t('Choose a dataset')] as [string, string]]), ...folders.map((k): [string, string] => [k.path, `${k.path || t('Main folder')} (${k.count})`])]} />
          : folders && <small>{t('No dataset folder with captions found (Settings › Folders)')}</small>}
      </div>
    </>
  )
}

function References({ p, write }: { p: EpochProject; write: (k: EpochSetup) => void }) {
  const [picker, setPicker] = useState<{ kind: 'variant' | 'lora'; anchor: Anchor }>()
  const list = useCharacters((s) => s.list)
  const add = (r: Reference) => { if (!p.references.some((x) => x.kind === r.kind && x.value === r.value)) write({ references: [...p.references, r] }) }
  const name = (r: Reference) => {
    if (r.kind === 'lora') return fileName(r.value).name
    const s = r.kind === 'variant' ? findVariant(list, r.value) : undefined
    return s ? fullTitle(variantCharacter(list, s.id)!, s) : r.value
  }
  return (
    <>
      {p.references.map((r) => <Chip key={r.kind + r.value} name={name(r)} remove={() => write({ references: p.references.filter((x) => x !== r) })}>{name(r)}</Chip>)}
      <Button icon={Plus} onClick={(e) => {
        const anchor = takeAnchor(e)
        openMenu(e, [
          ...p.previous_winners.slice(0, 6).map((k) => ({ name: t('Earlier winner: {name}', { name: k.name }), shortcut: k.detail, run: () => add({ kind: 'winner' as const, value: k.id }) })), ...(p.previous_winners.length ? ['-' as const] : []),
          { name: t('Choose a character'), run: () => setPicker({ kind: 'variant', anchor }) }, { name: t('Choose a LoRA file'), run: () => setPicker({ kind: 'lora', anchor }) },
        ])
      }}>{t('Add reference')}</Button>
      {picker?.kind === 'variant' && <CharacterPicker anchor={picker.anchor} selected={p.references.map((r) => r.value)} onClose={() => setPicker(undefined)} onSelect={(_k, s) => add({ kind: 'variant', value: s.id })} />}
      {picker?.kind === 'lora' && <LoraPicker anchor={picker.anchor} family={p.family} onClose={() => setPicker(undefined)} onSelect={(value) => add({ kind: 'lora', value })} />}
    </>
  )
}

function SecondTraining({ p, write }: { p: EpochProject; write: (k: EpochSetup) => void }) {
  const trainings = useEngine((s) => s.trainings)
  const left = p.sibling_trainings.filter((k) => !p.extras.some((e) => e.id === k.id))
  return (
    <>
      <Row name={t('Second training')} note={p.extras.length ? undefined : t('Compared in the same grid')}>
        {p.extras.map((e) => { const name = trainings.find((x) => x.id === e.id)?.name ?? e.id; return <Chip key={e.id} name={name} remove={() => write({ extras: p.extras.filter((x) => x.id !== e.id) })}>{name}</Chip> })}
        {left.length > 0 ? <Button icon={Plus} onClick={(e) => openMenu(e, left.slice(0, 20).map((k) => ({ name: k.name, shortcut: k.detail, run: () => write({ extras: [...p.extras, { id: k.id }] }) })))}>{t('Add training')}</Button>
          : !p.extras.length && <span className="dim">{t('No other training in the folder')}</span>}
      </Row>
      {p.extras.map((e) => {
        const x = trainings.find((y) => y.id === e.id)
        return x && <Row key={e.id} name={x.name}><EpochSelection list={x.epochs} selected={e.epochs ?? []} onChange={(epochs) => epochs.length && write({ extras: p.extras.map((y) => y.id === e.id ? { ...y, epochs } : y) })} /></Row>
      })}
    </>
  )
}

function TriggerAndBase({ p }: { p: EpochProject }) {
  const trigger = useInstantText(`epoch-trigger:${p.id}`, p.trigger, (t) => writeProject(p.id, { trigger: t }, true), { onLeave: true, singleRow: t('Trigger') })
  const base = useInstantText(`epoch-base:${p.id}`, p.base, (t) => writeProject(p.id, { base: t }, true))
  return (
    <section>
      <Row name={t('Trigger')}><input className="field text" aria-label={t('Trigger')} spellCheck={false} value={trigger.text} onChange={(e) => trigger.write(e.target.value)} onBlur={() => void trigger.process()} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} /></Row>
      <label className="labeled">{t('Base prompt')}<PromptField className="field" row={3} aria-label={t('Base prompt')} value={base.text} onChange={base.write} onBlur={() => void base.process()} /><RecordStatus a={base} /></label>
    </section>
  )
}

export function Setup({ p }: { p: EpochProject }) {
  const tests = useLab((s) => s.testPrompts)
  const [edit, setEdit] = useState(false)
  const job = useGridJob(p.grid.id)
  useEffect(() => { if (!tests) void readTestPrompts() }, [tests])
  const write = (k: EpochSetup) => void writeProject(p.id, k)
  // Empty lines are kept, so the line under the cursor does not vanish while typing.
  const own = useInstantText(`epoch-own:${p.id}`, p.prompts.map((x) => x.prompt).join('\n'), (t) => writeProject(p.id, { prompts: t ? t.split('\n').map((prompt) => ({ prompt })) : [] }, true))
  const existing = p.epoch_list.filter((e) => !e.gone).map((e) => e.key)
  const all = existing.every((e) => p.epochs.includes(e))
  const fresh = p.epoch_list.filter((e) => e.new && !p.epochs.includes(e.key))
  const hasTests = p.grid.cells.length > 0
  const { counts } = p.grid
  const left = toGenerate(counts)
  const eliminated = p.grid.columns.filter((c) => c.status === 'eliminated')
  // Epochs eliminated at every strength
  const eliminatedEpoch = new Set(eliminated.map((c) => c.key.replace(/^e:/, '').replace(/\|[^|]*$/, '')).filter((k) => p.grid.columns.every((c) => !c.key.startsWith(`e:${k}|`) || c.status === 'eliminated')))
  const start = async (extra?: EpochSetup) => { if (extra && !await writeProject(p.id, extra)) return; await generateGrid(p.grid.id) }
  const info: [string, string | null][] = [
    [t('Trigger'), p.trigger], [t('Dataset'), p.info.image ? tn(p.info.image, '{n} image', '{n} images') : null], ['Dim / alpha', p.info.dim ? `${p.info.dim} / ${p.info.alpha ?? '?'}` : null],
    ['LR', p.info.lr], [t('Base model'), fileName(p.info.model).name],
  ]
  return (
    <div className="setup">
      <div className="setup-main">
        <dl className="training-info">{info.map(([name, d]) => d && <div key={name}><dt>{name}</dt><dd title={d}>{d}</dd></div>)}</dl>
        <section>
          <h3>{t('Epochs')}<LinkButton onClick={() => write({ epochs: all ? [] : existing })}>{all ? t('None') : t('All')}</LinkButton></h3>
          <EpochSelection list={p.epoch_list} selected={p.epochs} eliminated={eliminatedEpoch} onChange={(epochs) => write({ epochs })} />
          <Row name={t('LoRA strength')}><StrengthField p={p} write={write} /></Row>
        </section>
        <Group name={t('Fidelity')} description={t('Captions of training images: does it look like the original?')} open={p.fidelity} onChange={(fidelity) => write({ fidelity })}>
          {!p.frames.length && p.dataset_frames.length > 0 && <p className="row-warning" role="status"><AlertTriangle size={14} /><span>{t('No images selected, so fidelity will not be tested')}</span><LinkButton name={t('Select random images for Fidelity')} onClick={() => write({ frames: randomFrames(p) })}>{tn(Math.min(RANDOM_FRAME, p.dataset_frames.length), 'Pick {n} random image', 'Pick {n} random images')}</LinkButton></p>}
          <Frames p={p} write={write} />
        </Group>
        <Group name={t('Flexibility')} description={t('New scenes from test prompts: does it follow the prompt?')} open={p.flexibility} onChange={(flexibility) => write({ flexibility })}>
          <div className="chips">
            {tests?.filter((t) => t.family === p.family).map((t) => <Selectable key={t.id} open={p.test_prompts.includes(t.id!)} hint={t.prompt} onClick={() => write({ test_prompts: change(p.test_prompts, t.id!) })}>{t.name}</Selectable>)}
            <LinkButton onClick={() => setEdit(true)}>{t('Edit')}</LinkButton>
          </div>
          <PromptField className="field" row={2} aria-label={t('Your own prompts')} placeholder={t('Your own prompts, one per line')} value={own.text} onChange={own.write} onBlur={() => void own.process()} /><RecordStatus a={own} />
        </Group>
        <Group name={t('Overfit')} description={t('Base prompt and trigger only: does it repeat its training images?')} open={p.overfit} onChange={(overfit) => write({ overfit })} />
        <section>
          <Row name={t('Seeds per prompt')}><LinkButton onClick={() => write({ new_seed: true })}>{t('New seeds')}</LinkButton><Segmented small label={t('Seeds per prompt')} value={String(p.seed_count)} onChange={(v) => write({ seed_count: Number(v) })} options={['1', '2', '3', '4'].map((x) => ({ value: x, name: x }))} /></Row>
          {p.family === 'anima' && <Row name={t('Quality')}><Segmented small label={t('Quality')} value={p.quality} onChange={(quality) => write({ quality })} options={[{ value: 'draft', name: t('Draft, template settings') }, { value: 'quality', name: t('Quality, 30 steps') }]} /></Row>}
          <Row name={t('Size')} note={t('For prompts without their own size')}><List label={t('Size')} value={p.size.join('x')} onChange={(v) => write({ size: v.split('x').map(Number) })} options={PRESET_SIZES.map((b): [string, string] => [`${b.w}x${b.h}`, `${sizeText(b.w, b.h)}, ${b.name}`])} /></Row>
          <Row name={t('References')}><References p={p} write={write} /></Row>
          <SecondTraining p={p} write={write} />
        </section>
        <TriggerAndBase p={p} />
      </div>
      <aside className="setup-summary">
        {hasTests && fresh.length > 0 && !job && (
          <div className="new-epoch"><i className="dot" /><span>{tn(fresh.length, 'New epoch: {list}', 'New epochs: {list}', { list: fresh.map(epochName).join(', ') })}</span><Button icon={Play} onClick={() => void start({ epochs: [...p.epochs, ...fresh.map((e) => e.key)] })}>{t('Add and start')}</Button></div>
        )}
        <strong>{tn(counts.total, '{n} image', '{n} images')}</strong>
        <p>{left ? <>{counts.total > left ? t('{ready} ready, {n} to generate', { ready: counts.total - left, n: left }) : t('{n} to generate', { n: left })}<br />{t('About {time}', { time: durationText(counts.estimated_seconds) })}</> : counts.total ? t('Everything is ready') : t('Select epochs and prompts')}</p>
        <small>{[
          tn(p.grid.columns.length - eliminated.length, '{n} column', '{n} columns'), tn(p.grid.rows.length, '{n} row', '{n} rows'),
          eliminated.length > 0 && t('{n} eliminated not included', { n: eliminated.length }), p.final && t('final round'),
        ].filter(Boolean).join(', ')}</small>
        {job ? <Button kind="main" className="full" onClick={() => write({ step: 2 })}>{job.status === 'running' ? t('Watch progress') : job.status === 'queued' ? t('Show queued test') : t('Show paused test')}<ArrowRight size={15} /></Button>
          : left || !counts.total ? <Button kind="main" icon={Play} className="full" disabled={!counts.total} onClick={() => void start()}>{p.same_setup ? t('Start with the same setup') : t('Start test')}</Button>
            : <Button kind="main" className="full" onClick={() => write({ step: 3 })}>{t('Review images')}<ArrowRight size={15} /></Button>}
        <LockSwitch p={p} />
      </aside>
      {edit && <TestPromptWindow family={p.family} onClose={() => setEdit(false)} />}
    </div>
  )
}
