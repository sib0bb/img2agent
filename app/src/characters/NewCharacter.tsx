// New character from a PNG or a LoRA. An unfinished form is still there after a restart.
import { useEffect, useRef, useState } from 'react'
import { FileImage, Layers2, Plus } from 'lucide-react'
import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { NewRecord } from '../api/types'
import { notify, attempt } from '../state/notification'
import { openCharacter } from '../state/characterScreen'
import { undoAction, findCharacter, readCharacters, selectVariant, useCharacters } from '../state/characters'
import { makePersistent } from '../state/persistent'
import { readyFamily } from '../state/setup'
import { t } from '../i18n'
import { cx, fileName, number, simplify } from '../shared/format'
import { LinkButton, Button, List, Row, NumberField, Segmented } from '../shared/Controls'
import { Popover, takeAnchor, Window, type Anchor } from '../shared/Layer'
import { LoraNote } from '../shared/LoraNote'
import { LoraPicker } from '../shared/LoraPicker'
import { PromptField } from '../shared/PromptField'

interface Draft {
  kind: 'png' | 'lora'
  name: string
  /** PNG: the whole base prompt; LoRA: the identity added to the template */
  text: string
  family: 'anima' | 'sdxl'
  image?: string
  field?: string
  fields?: [string, string][]
  lora?: string
  strength?: number
  style?: string
  characterId?: string
  variantName?: string
}
const useDraft = create<{ draft?: Draft }>()(() => ({}))
makePersistent('new-character', useDraft, (s) => ({ draft: s.draft }))
const write = (p: Partial<Draft>) => useDraft.setState((s) => ({ draft: s.draft && { ...s.draft, ...p } }))

/** "alice_anima-000012" or "Alice (Anima)_00031_FAV.png" → "Alice" */
export function guessFromName(file: string): string {
  const name = file.replace(/\.\w+$/, '').replace(/_\d+_?(FAV)?$/, '').replace(/[-_ ]?0*\d{4,}$/, '').replace(/\s*\([^)]*\)/g, '')
    .replace(/[_-]+/g, ' ').replace(/ (anima|wai|sdxl|illustrious|ilxl|lora|style)\b.*$/i, '').trim()
  return name.replace(/(^|\s)\p{Ll}/gu, (h) => h.toLocaleUpperCase('en'))
}

async function startFromPng(f: File): Promise<void> {
  const uploaded = await attempt(async () => api('POST /upload', { query: { name: f.name }, body: await f.arrayBuffer() }))
  if (!uploaded) return
  const summary = await attempt(() => api('GET /png-summary', { query: { image: uploaded.image } }))
  if (!summary) return
  const estimate = guessFromName(f.name)
  useDraft.setState({ draft: {
    kind: 'png', name: /^comfyui$/i.test(estimate) ? '' : estimate, text: summary.prompt, family: summary.family as Draft['family'], image: uploaded.image,
    field: summary.prompt_field, fields: summary.fields.map((a) => [a.field, a.label]),
  } })
}

async function startFromLora(lora: string, family: Draft['family']): Promise<void> {
  const l = await attempt(() => api('GET /lora', { query: { name: lora } }))
  if (l) useDraft.setState({ draft: { kind: 'lora', name: guessFromName(fileName(lora).name), text: l.identity, family: l.family === 'sdxl' || l.family === 'anima' ? l.family : family, lora: l.name } })
}

function StartPopover({ anchor, onClose }: { anchor: Anchor; onClose: () => void }) {
  const [lora, setLora] = useState(false)
  const [over, setOver] = useState(false)
  const file = useRef<HTMLInputElement>(null)
  const take = (f?: File) => { if (f) { onClose(); void startFromPng(f) } }
  const plain = <LinkButton onClick={() => { onClose(); useDraft.setState({ draft: { kind: 'lora', name: '', text: '', family: readyFamily() } }) }}>{t('Without a LoRA, from the template only')}</LinkButton>
  if (lora) {
    return <LoraPicker anchor={anchor} onClose={onClose} onSelect={(name, family) => void startFromLora(name, family)}
      footer={plain} />
  }
  return (
    <Popover anchor={anchor} onClose={onClose} width={330} className="fill new-character" name={t('New character')}>
      <button type="button" className={cx('large-option', over && 'over')} onClick={() => file.current!.click()} onDragLeave={() => setOver(false)}
        onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); setOver(true) }} onDrop={(e) => { e.preventDefault(); e.stopPropagation(); take(e.dataTransfer.files[0]) }}><FileImage size={22} strokeWidth={1.5} /><b>{t('From a PNG')}</b><small>{t('Drop one here or click to choose')}</small></button>
      <button type="button" className="large-option" onClick={() => setLora(true)}><Layers2 size={22} strokeWidth={1.5} /><b>{t('From a LoRA')}</b><small>{t('Uses the template of its model family')}</small></button>
      <footer>{plain}</footer>
      <input ref={file} type="file" accept="image/png" hidden onChange={(e) => take(e.target.files?.[0])} />
    </Popover>
  )
}

export function NewCharacterButton({ main }: { main?: boolean }) {
  const [anchor, setAnchor] = useState<Anchor>()
  const draft = useDraft((s) => s.draft)
  return (
    <>
      <Button icon={Plus} active={!!anchor && !main} kind={main ? 'main' : undefined} className="solid" onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}>{t('New character')}</Button>
      {anchor && <StartPopover anchor={anchor} onClose={() => setAnchor(undefined)} />}
      {draft && <NewCharacterWindow draft={draft} />}
    </>
  )
}

function NewCharacterWindow({ draft: d }: { draft: Draft }) {
  const list = useCharacters((s) => s.list)
  const [error, setError] = useState<ApiError>()
  const [style, setStyle] = useState<Anchor>()
  const [running, setRunning] = useState(false)
  const sameNamed = list?.find((k) => simplify(k.name) === simplify(d.name.trim()))
  const target = findCharacter(list, d.characterId)
  const close = () => useDraft.setState({ draft: undefined })
  useEffect(() => setError(undefined), [d])

  async function add() {
    setRunning(true)
    const shared = { name: d.name.trim(), character_id: target?.id, variant_name: target ? d.variantName?.trim() : undefined }
    try {
      const fresh: NewRecord = d.kind === 'png'
        ? await api('POST /characters/png', { body: { ...shared, image: d.image!, base_prompt: d.text, prompt_field: d.field } })
        : await api('POST /characters', { body: { ...shared, lora: d.lora, lora_strength: d.strength, style_lora: d.style, family: d.family, identity: d.text } })
      close()
      await readCharacters([fresh.character.id])
      selectVariant(fresh.character.id, fresh.variant_id)
      openCharacter(fresh.character.id)
      notify(target ? t('New variant added to {name}', { name: target.name }) : t('{name} added', { name: fresh.character.name }), undoAction(fresh.history))
    } catch (h) {
      if (h instanceof ApiError) setError(h)
      else throw h
    } finally { setRunning(false) }
  }
  return (
    <Window name={t('New character')} onClose={close} width={540} className="new-window">
      <h2>{d.kind === 'png' ? t('New character from a PNG') : d.lora ? t('New character from a LoRA') : t('New character from the template')}</h2>
      <div>
        <Row name={t('Name')}><input data-first-focus="" className="field" aria-label={t('Name')} value={d.name} spellCheck={false} onChange={(e) => write({ name: e.target.value })} /></Row>
        {(sameNamed || target) && (
          <Row name={t('Save as')}><Segmented label={t('Save as')} value={target ? 'variant' : 'new'} onChange={(v) => write(v === 'variant' ? { characterId: sameNamed?.id, variantName: d.variantName ?? '2' } : { characterId: undefined })}
            options={[{ value: 'new', name: t('Separate character') }, { value: 'variant', name: t('Variant of {name}', { name: (target ?? sameNamed)!.name }) }]} /></Row>
        )}
        {target && <Row name={t('Variant name')}><input className="field" aria-label={t('Variant name')} value={d.variantName ?? ''} onChange={(e) => write({ variantName: e.target.value })} /></Row>}
        {d.kind === 'lora' && !d.lora && <Row name={t('Template')}><Segmented label={t('Model family')} value={d.family} onChange={(family) => write({ family, style: undefined })} options={[{ value: 'anima', name: 'Anima' }, { value: 'sdxl', name: 'SDXL' }]} /></Row>}
        {d.lora && <Row name="LoRA"><span className="value shorten" title={d.lora}>{fileName(d.lora).name}, {d.family === 'sdxl' ? 'SDXL' : 'Anima'}</span><NumberField label={t('LoRA strength')} step={0.05} max={2} value={d.strength} placeholder={d.family === 'sdxl' ? number(0.85) : number(1)} onChange={(strength) => write({ strength })} /></Row>}
        {d.lora && <Row name={t('Style LoRA')} note={t('LoRAs in a folder with “style” in its name')}>{d.style && <LinkButton onClick={() => write({ style: undefined })}>{t('Remove')}</LinkButton>}<Button className="shorten" onClick={(e) => setStyle(takeAnchor(e))}>{d.style ? fileName(d.style).name : t('None')}</Button></Row>}
        {d.kind === 'png' && (d.fields?.length ?? 0) > 1 && <Row name={t('Prompt field')}><List label={t('Prompt field')} value={d.field ?? ''} options={d.fields!} onChange={(field) => write({ field })} /></Row>}
      </div>
      <label className="labeled">{d.kind === 'png' ? t('Base prompt (delete the tags that describe the scene)') : t('Trigger and character description')}
        <PromptField className="field" row={d.kind === 'png' ? 7 : 4} aria-label={d.kind === 'png' ? t('Base prompt') : t('Trigger and character description')} value={d.text} onChange={(text) => write({ text })} /></label>
      {d.lora && <LoraNote name={d.lora} onAdd={(tags) => write({ text: d.text.trim() ? `${d.text.replace(/[\s,]+$/, '')}, ${tags}` : tags })} />}
      {error && <p className="warning-text" role="alert">{error.message} {error.hint}</p>}
      <footer><Button onClick={close}>{t('Cancel')}</Button><Button kind="main" disabled={!d.name.trim() || running} onClick={() => void add()}>{t('Add')}</Button></footer>
      {style && <LoraPicker anchor={style} family={d.family} onClose={() => setStyle(undefined)} onSelect={(name) => write({ style: name })} />}
    </Window>
  )
}
