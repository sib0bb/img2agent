// The same change on every selected character. The preview updates while typing; nothing is saved before the button is pressed.
import { useEffect, useMemo, useState } from 'react'
import { Merge } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { Character, LoraOperation, Variant, BulkRequest, BulkResult } from '../api/types'
import { notify, attempt } from '../state/notification'
import { read, persist } from '../state/persistent'
import { activeVariant, undoAction, readCharacters, useCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { sizeText, fileName, number } from '../shared/format'
import { PRESET_SIZES } from '../shared/resolution'
import { Switch, LinkButton, Section, Button, List, Row, NumberField, Segmented } from '../shared/Controls'
import { DiffRows } from '../shared/diffs'
import { useDelayed } from '../shared/hooks'
import { takeAnchor, type Anchor } from '../shared/Layer'
import { LoraPicker } from '../shared/LoraPicker'
import { PromptField } from '../shared/PromptField'

const MIXED = t('Mixed')
const MAX_DIFFS = 40
const DRAFT = 'bulk-edit'

interface BulkForm {
  model: string; size: string; steps?: number; cfg?: number; sampler: string; scheduler: string
  baseOperation: 'add' | 'find'; base: string; find: string; replacement: string; negative: string
  lora: '' | LoraOperation['operation']; loraName: string; loraStrength?: number
}
const EMPTY: BulkForm = { model: '', size: '', sampler: '', scheduler: '', baseOperation: 'add', base: '', find: '', replacement: '', negative: '', lora: '', loraName: 'character' }

/** Form to request; undefined when every field is empty. */
export function bulkRequest(f: BulkForm, variants: string[]): Omit<BulkRequest, 'dry_run'> | undefined {
  const request: Omit<BulkRequest, 'dry_run'> = { variants }
  if (f.model) request.model = f.model
  if (f.size) [request.width, request.height] = f.size.split('×').map(Number)
  if (f.steps !== undefined) request.steps = f.steps
  if (f.cfg !== undefined) request.cfg = f.cfg
  if (f.sampler) request.sampler = f.sampler
  if (f.scheduler) request.scheduler = f.scheduler
  if (f.baseOperation === 'add' ? f.base.trim() : f.find.trim()) request.base = f.baseOperation === 'add' ? { operation: 'add', text: f.base } : { operation: 'find', find: f.find, replacement: f.replacement }
  if (f.negative.trim()) request.negative = { operation: 'add', text: f.negative }
  if (f.lora === 'strength' ? f.loraStrength !== undefined : f.lora && (f.lora === 'remove' || !['character', 'style'].includes(f.loraName))) request.lora = { operation: f.lora as LoraOperation['operation'], name: f.loraName, strength: f.loraStrength }
  return Object.keys(request).length > 1 ? request : undefined
}

function shared<T>(variants: Variant[], take: (s: Variant) => T): string {
  const values = new Set(variants.map(take))
  const [first] = values
  return values.size !== 1 ? MIXED : typeof first === 'number' ? number(first) : String(first ?? '')
}

export function BulkEdit({ characters, onMerge }: { characters: Character[]; onMerge: () => void }) {
  const currentVariant = useCharacters((s) => s.currentVariant)
  const { models, samplers, schedulers } = useEngine((s) => s.options)
  const [all, setAll] = useState(false)
  const [f, setF] = useState(() => read<BulkForm>(DRAFT) ?? EMPTY)
  useEffect(() => persist(DRAFT, () => f === EMPTY ? undefined : f), [f])
  const [result, setResult] = useState<BulkResult | string>()
  const [anchor, setAnchor] = useState<Anchor>()
  const write = (p: Partial<BulkForm>) => setF((x) => ({ ...x, ...p }))
  const variants = useMemo(() => characters.flatMap((k) => all ? k.variants : [activeVariant(k, currentVariant)]), [characters, all, currentVariant])
  const request = useMemo(() => bulkRequest(f, variants.map((s) => s.id)), [f, variants])
  const delayed = useDelayed(request, 300)
  useEffect(() => {
    if (!delayed) { setResult(undefined); return }
    const stop = new AbortController()
    api('POST /characters/bulk', { body: { ...delayed, dry_run: true }, signal: stop.signal }).then(setResult, (h: unknown) => {
      if (!stop.signal.aborted) setResult(h instanceof ApiError ? `${h.message} ${h.hint}`.trim() : String(h))
    })
    return () => stop.abort()
  }, [delayed])
  const plan = request && typeof result === 'object' ? result : undefined
  const current = request === delayed

  async function apply() {
    if (!request) return
    const s = await attempt(() => api('POST /characters/bulk', { body: { ...request, dry_run: false } }))
    if (!s) return
    await readCharacters()
    setF(EMPTY)
    notify(tn(s.changing.length, '{n} variant changed', '{n} variants changed'), undoAction(s.history))
  }
  const families = new Set(variants.map((s) => s.family))
  const modelList = [...families].flatMap((a) => models[a] ?? [])
  return (
    <>
      <div className="character-actions"><Button icon={Merge} className="full" onClick={onMerge}>{t('Merge into one character')}</Button></div>
      <Section name={t('Bulk edit')} right={request && <LinkButton onClick={() => setF(EMPTY)}>{t('Reset')}</LinkButton>}>
        <div>
          {characters.some((k) => k.variants.length > 1) && <Row name={t('Apply to all variants')}><Switch label={t('Apply to all variants')} open={all} onChange={setAll} /></Row>}
          <Row name={t('Model')} changed={!!f.model}><List label={t('Model')} value={f.model} onChange={(model) => write({ model })} options={[['', fileName(shared(variants, (s) => s.model)).name], ...modelList.map((m): [string, string] => [m, fileName(m).name])]} /></Row>
          <Row name={t('Size')} changed={!!f.size}><List label={t('Size')} value={f.size} onChange={(size) => write({ size })} options={[['', shared(variants, (s) => sizeText(s.width, s.height))], ...PRESET_SIZES.map((b) => sizeText(b.w, b.h))]} /></Row>
          <Row name={t('Steps')} changed={f.steps !== undefined}><NumberField label={t('Steps')} wide min={1} max={150} value={f.steps} placeholder={shared(variants, (s) => s.steps)} onChange={(steps) => write({ steps })} /></Row>
          <Row name="CFG" changed={f.cfg !== undefined}><NumberField label="CFG" wide step={0.1} max={30} value={f.cfg} placeholder={shared(variants, (s) => s.cfg)} onChange={(cfg) => write({ cfg })} /></Row>
          <Row name={t('Sampler')} changed={!!f.sampler}><List label={t('Sampler')} value={f.sampler} onChange={(sampler) => write({ sampler })} options={[['', shared(variants, (s) => s.sampler)], ...samplers]} /></Row>
          <Row name={t('Scheduler')} changed={!!f.scheduler}><List label={t('Scheduler')} value={f.scheduler} onChange={(scheduler) => write({ scheduler })} options={[['', shared(variants, (s) => s.scheduler)], ...schedulers]} /></Row>
          <Row name="LoRA" changed={!!request?.lora}><List label={t('LoRA change')} value={f.lora} options={[['', t('Keep as is')], ['strength', t('Change strength')], ['add', t('Add')], ['remove', t('Remove')]]}
            onChange={(v) => write({ lora: v as BulkForm['lora'], loraName: v === 'add' ? '' : 'character', loraStrength: undefined })} /></Row>
          {(f.lora === 'strength' || f.lora === 'remove') && <Row name={t('Which one')}><List label={t('Which LoRA')} value={f.loraName} onChange={(loraName) => write({ loraName })} options={loraOptions(variants)} /></Row>}
          {f.lora === 'add' && <Row name={t('File')}><Button className="shorten" onClick={(e) => setAnchor(takeAnchor(e))}>{f.loraName ? fileName(f.loraName).name : t('Choose')}</Button></Row>}
          {(f.lora === 'strength' || f.lora === 'add') && <Row name={t('Strength')}><NumberField label={t('LoRA strength')} wide step={0.05} max={2} value={f.loraStrength} placeholder={f.lora === 'add' ? t('Auto') : ''} onChange={(loraStrength) => write({ loraStrength })} /></Row>}
        </div>
        <Segmented small label={t('Base prompt change')} value={f.baseOperation} onChange={(baseOperation) => write({ baseOperation })} options={[{ value: 'add', name: t('Add to base') }, { value: 'find', name: t('Find and replace') }]} />
        {f.baseOperation === 'add' ? <PromptField className="field" row={2} aria-label={t('Add to the end of the base prompt')} placeholder={t('Added to the end of the base prompt')} value={f.base} onChange={(base) => write({ base })} />
          : <><PromptField className="field" row={1} aria-label={t('Find')} placeholder={t('Find')} value={f.find} onChange={(find) => write({ find })} /><PromptField className="field" row={1} aria-label={t('Replace with')} placeholder={t('Replace with (empty deletes it)')} value={f.replacement} onChange={(replacement) => write({ replacement })} /></>}
        <label className="labeled">{t('Add to negative')}<PromptField className="field" row={2} aria-label={t('Add to negative')} value={f.negative} onChange={(negative) => write({ negative })} /></label>
      </Section>
      {request && (
        <div className="bulk-preview">
          {typeof result === 'string' && <p className="warning-text" role="alert">{result}</p>}
          {plan?.errors.map((h) => <p key={h.name} className="warning-text">{h.name}: {h.error}</p>)}
          {plan && (
            <div className="history">
              {plan.changing.slice(0, MAX_DIFFS).map((d) => <div key={d.id}><span><b>{d.name}</b><DiffRows diffs={d.diffs} /></span></div>)}
              {plan.changing.length > MAX_DIFFS && <small>{tn(plan.changing.length - MAX_DIFFS, 'and {n} more variant', 'and {n} more variants')}</small>}
              {plan.same > 0 && <small>{tn(plan.same, '{n} variant stays the same', '{n} variants stay the same')}</small>}
            </div>
          )}
          <Button kind="main" className="full" disabled={!current || !plan?.changing.length || plan.errors.length > 0} onClick={() => void apply()}>{plan?.changing.length ? tn(plan.changing.length, 'Apply to {n} variant', 'Apply to {n} variants') : t('Nothing to change')}</Button>
        </div>
      )}
      {anchor && <LoraPicker anchor={anchor} family={variants[0]?.family} onClose={() => setAnchor(undefined)} onSelect={(loraName) => write({ loraName })} />}
    </>
  )
}

/** LoRAs used by the selection, with how many variants use each. */
function loraOptions(variants: Variant[]): [string, string][] {
  const counts = new Map<string, number>()
  for (const s of variants) for (const l of s.loras) counts.set(l.name, (counts.get(l.name) ?? 0) + 1)
  return [['character', t('Character LoRA')], ['style', t('Style LoRA')], ...[...counts].sort((a, b) => b[1] - a[1]).map(([name, n]): [string, string] => [name, `${fileName(name).name} (${n})`])]
}
