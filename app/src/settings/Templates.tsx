import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { Template, TemplateChanges, VariantChanges } from '../api/types'
import { notify, attempt } from '../state/notification'
import { listenEvent } from '../state/connect'
import { LinkButton, Button, Segmented } from '../shared/Controls'
import { CharacterText } from '../shared/CharacterField'
import { CharacterPicker } from '../shared/CharacterPicker'
import { takeAnchor, type Anchor } from '../shared/Layer'
import { LoraChain } from '../shared/LoraChain'
import { VariantSettings } from '../shared/VariantSettings'
import { t } from '../i18n'

type Family = Template['family']

/** Starting settings for characters added from a LoRA and for epoch tests. */
export function Templates() {
  const [family, setFamily] = useState<Family>('anima')
  const [templates, setTemplates] = useState<Template[]>()
  const [anchor, setAnchor] = useState<Anchor>()
  const read = useCallback(() => void attempt(() => api('GET /templates')).then((s) => { if (s) setTemplates(s) }), [])
  useEffect(() => { read(); return listenEvent((o) => { if (o.kind === 'templates') read() }) }, [read])
  const s = templates?.find((x) => x.family === family)
  const change = async (body: TemplateChanges) => {
    const fresh = await api('PATCH /templates/{family}', { path: { family }, body })
    setTemplates((l) => l?.map((x) => x.family === family ? fresh : x))
  }
  const save = (changes: VariantChanges) => change({ changes })
  const revertTemplate = () => void attempt(async () => { await change({ revert: true }); notify(t('Template reverted'), { action: { name: t('Undo'), run: revertTemplate } }) })
  return (
    <>
      <div className="side-by-side"><Segmented label={t('Family')} value={family} onChange={setFamily} options={[{ value: 'anima', name: 'Anima' }, { value: 'sdxl', name: 'SDXL' }]} />
        <span className="spacer" />{s?.previous_exists && <LinkButton onClick={revertTemplate}>{t('Revert')}</LinkButton>}
        <Button active={!!anchor} className="solid" onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}>{t('Copy from character')}</Button></div>
      {s && (
        <div key={family} className="template">
          <div className="box"><VariantSettings variant={s.setting} save={save} /></div>
          <CharacterText label={t('Base prompt')} row={3} storeKey={`template-base:${family}`} saved={s.setting.base_prompt} save={(base_prompt) => save({ base_prompt })} />
          {s.setting.negative !== null && <CharacterText label={t('Negative prompt')} row={3} storeKey={`template-negative:${family}`} saved={s.setting.negative} save={(negative) => save({ negative })} />}
          <h3>{t('LoRAs added to every character')}</h3>
          <div className="box filled"><LoraChain variant={s.setting} save={save} /></div>
        </div>
      )}
      {anchor && <CharacterPicker anchor={anchor} selected={[]} onClose={() => setAnchor(undefined)} onSelect={(k, variant) => void attempt(async () => {
        await change({ source_variant: variant.id })
        if (variant.family !== family) setFamily(variant.family)
        notify(t('Template now uses the settings of {name}', { name: k.name }), { action: { name: t('Undo'), run: revertTemplate } })
      })} />}
    </>
  )
}
