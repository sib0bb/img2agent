// The LoRAs of a variant: strength, note, page link, replace, remove, repair a moved file.
import { useState } from 'react'
import { AlertTriangle, ExternalLink, MoreHorizontal, Plus, Replace, StickyNote, X } from 'lucide-react'
import { api } from '../api/client'
import { shell } from '../api/shell'
import type { LoraInfo, Variant, VariantChanges } from '../api/types'
import { attempt } from '../state/notification'
import { fileName, number } from './format'
import { LinkButton, Button, Label, Slider, NumberField } from './Controls'
import { useInstantNumber } from './hooks'
import { takeAnchor, openMenu, type Anchor } from './Layer'
import { LoraNote } from './LoraNote'
import { LoraPicker } from './LoraPicker'
import { t } from '../i18n'

type Save = (d: VariantChanges) => Promise<unknown>

function Lora({ l, variant, save, repair }: { l: LoraInfo; variant: Variant; save: Save; repair?: () => void }) {
  const [strength, write] = useInstantNumber(l.strength, (v) => save({ lora_strength: { [l.no]: v } }))
  const [note, setNote] = useState(false)
  const [change, setChange] = useState<Anchor>()
  const { name } = fileName(l.name)
  const problem = variant.problems.find((s) => s.kind === 'lora' && s.no === l.no)
  return (
    <div className="lora">
      <div>
        <b title={l.name}>{name}</b>{l.style && <Label>{t('Style')}</Label>}
        <Button icon={StickyNote} hint={note ? t('Hide note') : t('Show note')} active={note} onClick={() => setNote(!note)} />
        <Button icon={MoreHorizontal} hint={t('LoRA actions')} onClick={(e) => {
          const anchor = takeAnchor(e)
          openMenu(e, [
            { name: t('Replace with another LoRA'), icon: Replace, run: () => setChange(anchor) },
            { name: t('Open its page'), icon: ExternalLink, disabled: !l.link, run: () => shell.openOutside(l.link) }, '-',
            { name: t('Remove LoRA'), icon: X, run: () => void attempt(() => save({ lora_remove: [String(l.no)] })) },
          ])
        }} />
      </div>
      {problem && (
        <p className="row-warning"><AlertTriangle size={14} /><span title={problem.suggestion || undefined}>{problem.suggestion ? t('File was moved') : problem.candidate_count ? t('File not found, but several others have the same name') : t('File not found')}</span>
          {problem.suggestion ? repair && <LinkButton onClick={repair}>{t('Repair')}</LinkButton> : <SelectLink onSelect={setChange} />}</p>
      )}
      <div><Slider label={t('{name} strength', { name })} min={0} max={1.5} step={0.05} value={strength} onChange={write} /><NumberField label={t('{name} strength value', { name })} step={0.05} min={-2} max={2} value={strength} placeholder={number(1)} onChange={(v) => v !== undefined && write(v)} /></div>
      {note && <LoraNote name={l.name} />}
      {change && <LoraPicker anchor={change} family={variant.family} except={variant.loras.map((x) => x.name)} onClose={() => setChange(undefined)} onSelect={(fresh) => void attempt(() => save({ lora_change: { [l.no]: fresh } }))} />}
    </div>
  )
}

const SelectLink = ({ onSelect }: { onSelect: (c: Anchor) => void }) => <button type="button" className="link-button" onClick={(e) => onSelect(takeAnchor(e))}>{t('Choose')}</button>

export function LoraChain({ variant, save, repair }: { variant: Variant; save: Save; repair?: () => void }) {
  const [anchor, setAnchor] = useState<Anchor>()
  return (
    <div className="loras">
      {variant.loras.map((l) => <Lora key={`${l.no}-${l.name}`} l={l} variant={variant} save={save} repair={repair} />)}
      <div className="side-by-side">
        <Button kind="plain" icon={Plus} active={!!anchor} onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}>{t('Add LoRA')}</Button>
        {!variant.loras.length && <small>{t('No LoRAs')}</small>}
      </div>
      {anchor && <LoraPicker anchor={anchor} family={variant.family} except={variant.loras.map((l) => l.name)} onClose={() => setAnchor(undefined)} onSelect={(name) => void attempt(() => save({ lora_add: [{ name }] }))}
        footer={<LinkButton onClick={() => void attempt(() => api('POST /show-in-folder', { body: { place: 'lora' } }))}>{t('Open folder')}</LinkButton>} />}
    </div>
  )
}
