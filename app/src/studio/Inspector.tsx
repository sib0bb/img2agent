import { useState } from 'react'
import { Dices, Plus, X } from 'lucide-react'
import type { Character, Variant } from '../api/types'
import { findVariant, variantCharacter, fullTitle, useCharacters } from '../state/characters'
import { EMPTY_CUSTOM, changeCustom, customCount, promptRows, useStudio } from '../state/studio'
import { ImageDetails } from '../image/ImageDetails'
import type { ImageItem } from '../image/item'
import { sizeText, cx, fileName, number } from '../shared/format'
import { PRESET_SIZES } from '../shared/resolution'
import { Switch, LinkButton, Section, Button, Slider, Row, NumberField, Segmented } from '../shared/Controls'
import { CharacterPicker } from '../shared/CharacterPicker'
import { takeAnchor, type Anchor } from '../shared/Layer'
import { LoraNote } from '../shared/LoraNote'
import { PromptField } from '../shared/PromptField'
import { t, tn } from '../i18n'

const RANDOM_LIMIT = 2 ** 32

function Settings({ variant }: { variant: Variant }) {
  const custom = useStudio((s) => s.custom)
  const rows = useStudio((s) => s.rows)
  const n = useStudio(customCount)
  const W = custom.width ?? variant.width
  const H = custom.height ?? variant.height
  const selectSize = (w: number, h: number) => changeCustom(w === variant.width && h === variant.height ? { width: undefined, height: undefined } : { width: w, height: h })
  const steps = variant.steps ?? 0
  const cfg = variant.cfg ?? 0
  return (
    <Section name={t('Settings')} storeKey="studio-settings" right={n > 0 && <LinkButton onClick={() => useStudio.setState({ custom: EMPTY_CUSTOM, extras: [], rows: false })}>{t('Reset')}</LinkButton>}>
      <div className="sizes">
        {PRESET_SIZES.map((b) => (
          <button key={b.name} type="button" aria-pressed={W === b.w && H === b.h} className={cx(W === b.w && H === b.h && 'selected')} onClick={() => selectSize(b.w, b.h)}>
            <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden><rect x={14 - b.w / 124} y={14 - b.h / 124} width={b.w / 62} height={b.h / 62} rx="2" /></svg><b>{b.name}</b><small>{sizeText(b.w, b.h)}</small>
          </button>
        ))}
      </div>
      <div>
        <Row name={t('Size')} changed={custom.width !== undefined}>
          <NumberField label={t('Width')} step={8} min={64} max={4096} value={W} onChange={(v) => v && H && selectSize(Math.round(v / 8) * 8, H)} /><span className="value">×</span>
          <NumberField label={t('Height')} step={8} min={64} max={4096} value={H} onChange={(v) => v && W && selectSize(W, Math.round(v / 8) * 8)} />
        </Row>
        <Row name={t('Steps')} changed={custom.steps !== undefined}>
          <Slider label={t('Steps')} min={1} max={50} step={1} value={custom.steps ?? steps} onChange={(v) => changeCustom({ steps: v === steps ? undefined : v })} reset={() => changeCustom({ steps: undefined })} />
          <NumberField label={t('Steps value')} min={1} max={150} value={custom.steps} placeholder={number(steps)} onChange={(v) => changeCustom({ steps: v })} />
        </Row>
        <Row name="CFG" changed={custom.cfg !== undefined}>
          <Slider label="CFG" min={0} max={12} step={0.1} value={custom.cfg ?? cfg} onChange={(v) => changeCustom({ cfg: v === cfg ? undefined : v })} reset={() => changeCustom({ cfg: undefined })} />
          <NumberField label={t('CFG value')} step={0.1} max={30} value={custom.cfg} placeholder={number(cfg)} onChange={(v) => changeCustom({ cfg: v })} />
        </Row>
        <Row name={t('Seed')} changed={custom.seed !== undefined}>
          <NumberField label={t('Seed')} wide value={custom.seed} placeholder={t('Random')} onChange={(v) => changeCustom({ seed: v === undefined ? undefined : Math.round(v) })} />
          {custom.seed !== undefined ? <Button icon={X} hint={t('Back to random')} onClick={() => changeCustom({ seed: undefined })} />
            : <Button icon={Dices} hint={t('Lock a seed')} onClick={() => changeCustom({ seed: Math.floor(Math.random() * RANDOM_LIMIT) })} />}
        </Row>
        <Row name={t('One prompt per line')} changed={rows}>{rows && <span className="value"><RowCount /></span>}<Switch label={t('One prompt per line')} open={rows} onChange={(v) => useStudio.setState({ rows: v })} /></Row>
      </div>
      <label className="labeled">{t('Add to negative prompt')}<PromptField className="field" row={2} aria-label={t('Add to negative prompt')} placeholder={t('For this generation only')} value={custom.negative} onChange={(v) => changeCustom({ negative: v })} /></label>
    </Section>
  )
}
const RowCount = () => tn(useStudio((s) => promptRows(s.prompt).length), '{n} prompt', '{n} prompts')

/** Applies to this generation only; the saved character is not changed. */
function CharacterSettings({ variant }: { variant: Variant }) {
  const custom = useStudio((s) => s.custom)
  const extras = useStudio((s) => s.extras.length)
  const changed = Object.keys(custom.lora).length > 0 || !!custom.base.trim()
  if (extras) return null
  const putLora = (no: number, v: number | undefined) => {
    const { [no]: _old, ...left } = custom.lora
    changeCustom({ lora: v === undefined || v === variant.loras.find((l) => l.no === no)?.strength ? left : { ...left, [no]: v } })
  }
  return (
    <Section name={t('LoRA and base prompt')} storeKey="studio-character" open={changed}>
      {variant.loras.map((l) => (
        <div key={l.no} className={cx('lora', custom.lora[l.no] !== undefined && 'changed')}><div><b title={l.name}>{fileName(l.name).name}</b></div>
          <div><Slider label={t('{name} strength', { name: fileName(l.name).name })} min={0} max={1.5} step={0.05} value={custom.lora[l.no] ?? l.strength ?? 1} onChange={(v) => putLora(l.no, v)} reset={() => putLora(l.no, undefined)} />
            <NumberField label={t('{name} strength value', { name: fileName(l.name).name })} step={0.05} max={2} value={custom.lora[l.no]} placeholder={number(l.strength ?? 1)} onChange={(v) => putLora(l.no, v)} /></div></div>
      ))}
      <label className="labeled">{t('Base prompt')}<PromptField className="field" row={3} aria-label={t('Base prompt for this generation')} placeholder={variant.base_prompt} value={custom.base} onChange={(v) => changeCustom({ base: v })} /></label>
      <div>{custom.base ? <LinkButton onClick={() => changeCustom({ base: '' })}>{t('Back to the saved base prompt')}</LinkButton> : <LinkButton onClick={() => changeCustom({ base: variant.base_prompt })}>{t('Start from the saved base prompt')}</LinkButton>}</div>
    </Section>
  )
}

function ExtraCharacters({ character }: { character: Character }) {
  const extras = useStudio((s) => s.extras)
  const list = useCharacters((s) => s.list)
  const [anchor, setAnchor] = useState<Anchor>()
  const change = (id: string) => useStudio.setState((s) => ({ extras: s.extras.includes(id) ? s.extras.filter((x) => x !== id) : [...s.extras, id] }))
  return (
    <Section name={t('Extra characters')} right={extras.length > 1 && <LinkButton onClick={() => useStudio.setState({ extras: [] })}>{t('Clear')}</LinkButton>}>
      <Row name={t('With the same prompt')} changed={extras.length > 0}><Button icon={Plus} active={!!anchor} className="solid" onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}>{t('Add')}</Button></Row>
      {extras.length > 0 && (
        <div className="chips">
          {extras.map((id) => {
            const k = variantCharacter(list, id)
            const s = findVariant(list, id)
            const name = k && s ? fullTitle(k, s) : t('Deleted')
            return <span key={id} className="chip">{name}<button type="button" aria-label={t('Remove {name}', { name })} onClick={() => change(id)}><X size={13} /></button></span>
          })}
        </div>
      )}
      {anchor && <CharacterPicker anchor={anchor} multi except={character.id} selected={extras} onSelect={(_k, s) => change(s.id)} onClose={() => setAnchor(undefined)} />}
    </Section>
  )
}

export function StudioInspector({ character, variant, item }: { character?: Character; variant?: Variant; item?: ImageItem }) {
  const [tab, setTab] = useState<'generation' | 'image'>('generation')
  return (
    <div className="inspector-inner">
      <div className="inspector-top"><Segmented label={t('Inspector')} value={tab} onChange={setTab} options={[{ value: 'generation', name: t('This generation') }, { value: 'image', name: t('Image') }]} /></div>
      <div className="inspector-body">
        {tab === 'image' ? item ? <ImageDetails key={item.key} item={item} /> : <p className="empty">{t('No image selected')}</p>
          : character && variant && (
            <>
              <Settings variant={variant} /><ExtraCharacters character={character} /><CharacterSettings variant={variant} />
              {variant.loras.length > 0 && (
                <Section name={t('LoRA notes')} storeKey="studio-note" open={false}>
                  {variant.loras.map((l) => <LoraNote key={l.name} name={l.name} onAdd={(tags) => useStudio.setState((s) => ({ prompt: s.prompt.trim() ? `${s.prompt.replace(/[\s,]+$/, '')}, ${tags}` : tags }))} />)}
                </Section>
              )}
            </>
          )}
      </div>
    </div>
  )
}

