// Left panel of the character and setting grids: columns, style LoRAs, the swept setting and prompts.
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Check, ChevronDown, Plus, X } from 'lucide-react'
import type { Row as GridRow, Variant, Column, ColumnInfo, SaveGrid, Sweep } from '../api/types'
import { notify } from '../state/notification'
import { findVariant, variantCharacter, fullTitle, useCharacters } from '../state/characters'
import { useTestSelection, clearTestSelection } from '../state/lab'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { cx, fileName, number } from '../shared/format'
import { PRESET_SIZES } from '../shared/resolution'
import { Switch, LinkButton, Section, Button, List, Row, NumberField, Segmented } from '../shared/Controls'
import { useInstantText } from '../shared/hooks'
import { RecordStatus } from '../shared/CharacterField'
import { CharacterPicker } from '../shared/CharacterPicker'
import { takeAnchor, type Anchor } from '../shared/Layer'
import { LoraPicker } from '../shared/LoraPicker'
import { PromptField } from '../shared/PromptField'
import { EMPTY_GRID, writeGrid, readTestPrompts, useLab, type GridMode } from './state'
import { startValues, sortValues, readValue, convertModel, NUMERIC, convertToColumns, SWEEP_SETTINGS, baseKey, type ColumnModel, type SweepSetting, type BaseColumn } from './columns'
import { Selectable } from './Setup'
import { shortName, TestPromptList, addTestPrompt, type Family } from './TestPrompts'

const FIRST_PROMPT = 3
const OWN_SEED = 1000

const variantName = (id: string | undefined) => {
  const { list } = useCharacters.getState()
  const s = findVariant(list, id)
  return s ? fullTitle(variantCharacter(list, s.id)!, s) : t('Deleted character')
}
const baseName = (t: BaseColumn) => t.variant_id ? variantName(t.variant_id) : fileName(t.file ?? '').name

/** A new grid starts with the first prompts of the family checked. */
export const firstPrompts = (family: Family) => (useLab.getState().testPrompts ?? []).filter((p) => p.family === family).slice(0, FIRST_PROMPT).map((p) => p.id!)

function CharacterColumns({ definition, columns, write }: { definition: SaveGrid; columns: ColumnInfo[]; write: (p: Partial<SaveGrid>) => void }) {
  useCharacters((s) => s.list)
  const [picker, setPicker] = useState<{ kind: 'variant' | 'lora' | 'style'; anchor: Anchor }>()
  const m = useMemo(() => convertModel(definition.columns ?? []), [definition.columns])
  const put = (p: Partial<ColumnModel>) => write({ columns: convertToColumns({ ...m, ...p }) })
  const changeBase = (t: BaseColumn, p: Partial<BaseColumn>) => put({ bases: m.bases.map((x) => x === t ? { ...x, ...p } : x) })
  const toggle = (t: Omit<BaseColumn, 'key'>) => {
    const key = baseKey(t)
    put(m.bases.some((x) => x.key === key)
      ? { bases: m.bases.filter((x) => x.key !== key), styles: m.styles.map((s) => ({ ...s, targets: s.targets.filter((h) => h !== key) })) } : { bases: [...m.bases, { ...t, key }] })
  }
  const familyOf = (t: BaseColumn) => t.variant_id ? findVariant(useCharacters.getState().list, t.variant_id)?.family : columns.find((c) => c.definition.file === t.file)?.family
  const open = (kind: 'variant' | 'lora' | 'style') => (e: React.MouseEvent) => setPicker({ kind, anchor: takeAnchor(e) })
  const close = () => setPicker(undefined)
  return (
    <>
      <Section name={t('Columns')} storeKey="lab-columns">
        {m.bases.map((b) => (
          <div key={b.key} className="lab-column">
            <div><b className="shorten" title={b.file}>{baseName(b)}</b>{b.file && <small>LoRA</small>}<Button icon={X} hint={t('Remove')} name={t('Remove {name}', { name: baseName(b) })} onClick={() => toggle(b)} /></div>
            {b.file && <div><input className="field" aria-label={t('Trigger of {name}', { name: baseName(b) })} placeholder={t('Trigger: from the LoRA note')} defaultValue={b.identity ?? ''} onBlur={(e) => { const v = e.target.value.trim() || null; if (v !== (b.identity ?? null)) changeBase(b, { identity: v }) }} />
              <NumberField label={t('Strength of {name}', { name: baseName(b) })} step={0.05} max={2} placeholder={number(1)} value={b.strength} onChange={(strength) => changeBase(b, { strength: strength ?? null })} /></div>}
          </div>
        ))}
        <div className="side-by-side"><Button icon={Plus} onClick={open('variant')}>{t('Character')}</Button><Button icon={Plus} onClick={open('lora')}>{t('LoRA file')}</Button></div>
      </Section>
      <Section name={t('Style LoRAs')} storeKey="lab-artstyle" right={m.bases.length > 0 && <button type="button" className="link-button" onClick={open('style')}>{t('Add')}</button>}>
        {m.styles.map((s) => {
          const name = fileName(s.name).name
          const change = (p: Partial<typeof s>) => put({ styles: m.styles.map((x) => x === s ? { ...x, ...p } : x) })
          return (
            <div key={s.name} className="lab-column">
              <div><b className="shorten" title={s.name}>{name}</b><NumberField label={t('Strength of {name}', { name })} step={0.05} max={2} placeholder={number(1)} value={s.strength} onChange={(strength) => change({ strength: strength ?? null })} /><Button icon={X} hint={t('Remove')} name={t('Remove {name}', { name })} onClick={() => put({ styles: m.styles.filter((x) => x !== s) })} /></div>
              <div className="chips">{m.bases.map((t) => { const open = s.targets.includes(t.key); return <Selectable key={t.key} open={open} onClick={() => { if (!open || s.targets.length > 1) change({ targets: open ? s.targets.filter((h) => h !== t.key) : [...s.targets, t.key] }) }}>{baseName(t)}</Selectable> })}</div>
            </div>
          )
        })}
        {m.styles.length > 0 ? <Row name={t('Also compare without the style')}><Switch label={t('Also compare without the style')} open={m.unstyled} onChange={(unstyled) => put({ unstyled })} /></Row>
          : <small>{t('Adds a style LoRA to the chosen columns, for this grid only')}</small>}
      </Section>
      {picker?.kind === 'variant' && <CharacterPicker multi anchor={picker.anchor} selected={m.bases.flatMap((t) => t.variant_id ?? [])} onClose={close} onSelect={(_k, s) => toggle({ variant_id: s.id })} />}
      {picker?.kind === 'lora' && <LoraPicker toTest anchor={picker.anchor} except={m.bases.flatMap((t) => t.file ?? [])} onClose={close} onSelect={(file) => toggle({ file, strength: null, identity: null })} />}
      {picker?.kind === 'style' && <LoraPicker toTest anchor={picker.anchor} except={m.styles.map((s) => s.name)} onClose={close} onSelect={(name, family) => {
        const targets = m.bases.filter((t) => (familyOf(t) ?? family) === family).map((t) => t.key)
        if (targets.length) put({ styles: [...m.styles, { name, strength: null, targets }] })
        else notify(t('This LoRA is for the other model family and fits none of the columns.'), { error: true })
      }} />}
    </>
  )
}

function SweepField({ sweep, write }: { sweep?: Sweep | null; write: (t: Sweep, newTest: boolean) => void }) {
  const options = useEngine((s) => s.options)
  const variant = useCharacters((s) => findVariant(s.list, sweep?.column.variant_id))
  const [anchor, setAnchor] = useState<Anchor>()
  const [extraAnchor, setExtraAnchor] = useState<Anchor>()
  const [text, setText] = useState('')
  const list = (setting: SweepSetting, s?: Variant) => setting === 'model' ? options.models[s?.family ?? 'anima'] ?? [] : setting === 'sampler' ? options.samplers : setting === 'scheduler' ? options.schedulers : []
  const extras = sweep?.extra_columns ?? []
  const setup = (s: Variant, setting: SweepSetting): Sweep => ({ column: { kind: 'variant', variant_id: s.id }, extra_columns: extras.filter((x) => x.variant_id !== s.id), setting, target: '', values: startValues(setting, s, list(setting, s)) })
  const picker = anchor && <CharacterPicker anchor={anchor} selected={variant ? [variant.id] : []} onClose={() => setAnchor(undefined)} onSelect={(_k, s) => write(setup(s, sweep?.setting ?? 'lora'), true)} />
  if (!sweep) return <Section name={t('Columns')} storeKey="lab-columns"><Button icon={Plus} onClick={(e) => setAnchor(takeAnchor(e))}>{t('Choose a character')}</Button>{picker}</Section>
  const { setting } = sweep
  const values = sweep.values ?? []
  const put = (l: string[]) => write({ ...sweep, values: sortValues(setting, l) }, false)
  function add() {
    const v = readValue(setting, text)
    if (v) put([...values, v])
    setText('')
  }
  const writeExtras = (extra_columns: Column[]) => write({ ...sweep, extra_columns, target: extra_columns.length ? '' : sweep.target }, false)
  const toggleExtra = (id: string) => { if (id !== sweep.column.variant_id) writeExtras(extras.some((x) => x.variant_id === id) ? extras.filter((x) => x.variant_id !== id) : [...extras, { kind: 'variant', variant_id: id }]) }
  const name = (v: string) => setting === 'resolution' ? v.replace('x', '×') : NUMERIC.includes(setting) ? number(Number(v)) : fileName(v).name
  const presets = setting === 'resolution' ? PRESET_SIZES.map((b) => `${b.w}x${b.h}`) : list(setting, variant)
  const written = NUMERIC.includes(setting) || setting === 'resolution'
  const toggle = (v: string) => put(values.includes(v) ? values.filter((x) => x !== v) : [...values, v])
  const loras = variant?.loras ?? []
  return (
    <Section name={t('Columns')} storeKey="lab-columns">
      <button type="button" className="character-select single" onClick={(e) => setAnchor(takeAnchor(e))}><b>{variantName(sweep.column.variant_id)}</b><ChevronDown size={14} /></button>
      {extras.map((x) => <div key={x.variant_id} className="lab-column"><div><b className="shorten">{variantName(x.variant_id)}</b><Button icon={X} hint={t('Remove')} name={t('Remove {name}', { name: variantName(x.variant_id) })} onClick={() => toggleExtra(x.variant_id!)} /></div></div>)}
      <div className="side-by-side"><Button icon={Plus} onClick={(e) => setExtraAnchor(takeAnchor(e))}>{t('Add character')}</Button></div>
      <Row name={t('Setting')}><List label={t('Setting')} value={setting} options={SWEEP_SETTINGS} onChange={(a) => variant && write(setup(variant, a as SweepSetting), true)} /></Row>
      {setting === 'lora' && !extras.length && loras.length > 1 && <Row name="LoRA"><List label="LoRA" value={sweep.target || loras.findLast((l) => !l.style)?.name || loras[0].name} options={loras.map((l) => [l.name, fileName(l.name).name])} onChange={(target) => write({ ...sweep, target }, true)} /></Row>}
      {setting === 'lora' && !loras.length && <small>{t('This character has no LoRA')}</small>}
      <div className="chips">
        {presets.map((v) => <Selectable key={v} open={values.includes(v)} onClick={() => toggle(v)}>{values.includes(v) && <Check size={13} strokeWidth={2.5} />}{name(v)}</Selectable>)}
        {values.filter((v) => !presets.includes(v)).map((v) => <span key={v} className="chip">{name(v)}<button type="button" aria-label={t('Remove {name}', { name: name(v) })} onClick={() => toggle(v)}><X size={13} /></button></span>)}
        {written && <input className={cx('field add-field', setting === 'resolution' && 'wide')} aria-label={t('Add a value')} placeholder={setting === 'resolution' ? '896×1152' : t('Add')} value={text} onChange={(e) => setText(e.target.value)} onBlur={add} onKeyDown={(e) => e.key === 'Enter' && add()} />}
      </div>
      {picker}
      {extraAnchor && <CharacterPicker multi anchor={extraAnchor} selected={[sweep.column.variant_id!, ...extras.map((x) => x.variant_id!)]} onClose={() => setExtraAnchor(undefined)} onSelect={(_k, s) => toggleExtra(s.id)} />}
    </Section>
  )
}

/** Collected with "Add to test": variants become columns, prompts are added to the list and checked. */
function useCollected(mode: GridMode, definition: SaveGrid, ready: boolean): void {
  const { variants, prompts } = useTestSelection()
  const list = useCharacters((s) => s.list)
  useEffect(() => {
    if (mode !== 'character' || !ready || !list || !variants.length && !prompts.length) return
    clearTestSelection()
    void (async () => {
      const m = convertModel(definition.columns ?? [])
      const fresh = variants.filter((id) => findVariant(list, id) && !m.bases.some((t) => t.variant_id === id))
      const before = useLab.getState().testPrompts ?? []
      const present = prompts.flatMap((p) => before.find((x) => x.prompt === p.prompt && x.seed === p.seed)?.id ?? [])
      const added = await addTestPrompt(prompts.filter((p) => p.prompt.trim() && !before.some((x) => x.prompt === p.prompt && x.seed === p.seed))
        .map((p) => ({ name: shortName(p.prompt), prompt: p.prompt, seed: p.seed, size: p.size, family: p.family })))
      await writeGrid(mode, { ...definition, columns: convertToColumns({ ...m, bases: [...m.bases, ...fresh.map((variant_id) => ({ key: `s:${variant_id}`, variant_id }))] }), test_prompts: [...new Set([...(definition.test_prompts ?? []), ...present, ...added])] })
      notify(t('Added to the test: {columns}, {prompts}', { columns: tn(fresh.length, '{n} column', '{n} columns'), prompts: tn(prompts.length, '{n} prompt', '{n} prompts') }))
    })()
  }, [mode, ready, list, variants, prompts]) // eslint-disable-line react-hooks/exhaustive-deps
}

export function GridSetup({ mode, definition: saved, columns, generated, ready }: {
  mode: GridMode; definition?: SaveGrid | null; columns: ColumnInfo[]
  /** The grid has images, so sweeping another character is a separate test */
  generated: boolean
  ready: boolean
}) {
  const tests = useLab((s) => s.testPrompts)
  useEffect(() => { if (!tests) void readTestPrompts() }, [tests])
  const gridFamily = columns.find((c) => c.family)?.family as Family | undefined
  const [selectedFamily, setFamily] = useState<Family>()
  const family = selectedFamily ?? gridFamily ?? 'anima'
  const creating = useLab((s) => s.creating[mode]?.definition)
  const definition = creating ?? saved ?? { ...EMPTY_GRID, test_prompts: firstPrompts(family) }
  const write = (p: Partial<SaveGrid>, fresh = false) => void writeGrid(mode, { ...definition, ...p }, fresh)
  useCollected(mode, definition, ready && !!tests)
  const ownRows = (text: string): GridRow[] => text ? text.split('\n').map((prompt, i) => ({ prompt, name: t('Own prompt {n}', { n: i + 1 }), seed: OWN_SEED + i })) : []
  const own = useInstantText(`lab-own:${mode}`, (definition.rows ?? []).map((s) => s.prompt).join('\n'), (t) => writeGrid(mode, { ...definition, rows: ownRows(t) }, false, true))
  function writeSweep(sweep: Sweep, newTest: boolean) {
    const s = findVariant(useCharacters.getState().list, sweep.column.variant_id)
    const changed = s && gridFamily && s.family !== gridFamily
    write({ sweep, ...(changed || !saved ? { test_prompts: firstPrompts(s?.family ?? family) } : {}) }, newTest && generated)
    if (changed) setFamily(undefined)
  }
  const section: ReactNode = mode === 'character' ? <CharacterColumns definition={definition} columns={columns} write={write} /> : <SweepField sweep={definition.sweep} write={writeSweep} />
  return (
    <aside className="lab-setup">
      {section}
      <Section name={t('Prompts')} storeKey="lab-prompts" right={<Segmented small label={t('Model family')} value={family} onChange={setFamily} options={[{ value: 'anima', name: 'Anima' }, { value: 'sdxl', name: 'SDXL' }]} />}>
        <TestPromptList family={family} selected={definition.test_prompts ?? []} onSelect={(test_prompts) => write({ test_prompts })} />
        <PromptField className="field" row={2} aria-label={t('Your own prompts')} placeholder={t('Your own prompts, one per line')} value={own.text} onChange={own.write} onBlur={() => void own.process()} /><RecordStatus a={own} />
        {(definition.test_prompts?.length ?? 0) > 0 && <LinkButton onClick={() => write({ test_prompts: [] })}>{t('Uncheck all')}</LinkButton>}
      </Section>
    </aside>
  )
}
