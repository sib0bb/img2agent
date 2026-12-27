// First-run checklist, in the empty Studio.
import type { ReactNode } from 'react'
import { Check } from 'lucide-react'
import { NewCharacterButton } from '../characters/NewCharacter'
import { cx } from '../shared/format'
import { Button, LinkButton } from '../shared/Controls'
import { COMFY_TEXT } from '../shell/ComfyStatus'
import { useCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { completing, setupFix, useFoundModels, useSetup } from '../state/setup'
import { goToSetting } from '../state/ui'
import { t } from '../i18n'

function Step({ no, name, text, done, children }: { no: number; name: string; text: string; done?: boolean; children?: ReactNode }) {
  return (
    <li className={cx('step', done && 'done')}>
      <i role="img" aria-label={done ? t('Done') : t('Step {n}', { n: no })}>{done ? <Check size={14} strokeWidth={2.5} /> : no}</i>
      <div><b>{name}</b><small>{text}</small></div>{!done && children}
    </li>
  )
}

export function GetStarted() {
  const setup = useSetup((s) => s.setup)
  const comfy = useEngine((s) => s.comfy.status)
  const empty = useCharacters((s) => !s.list?.length)
  const items = setup?.items ?? []
  // The first of ComfyUI and its output folder that needs something.
  const link = items.find((i) => (i.id === 'comfy' || i.id === 'output_folder') && i.state !== 'ok')
  const fix = comfy === 'closed' || comfy === 'open' ? link && setupFix(link) : undefined
  const connected = !!setup?.connected
  const models = !!setup?.models
  const found = connected ? completing(items) : []
  const kind = (first: boolean) => first ? 'main' as const : undefined
  return (
    <section className="get-started" aria-label={t('Get started')}>
      <h2>{t('Get started')}</h2>
      <ol className="box">
        <Step no={1} name={t('Connect ComfyUI')} done={connected} text={connected ? items[0].detail : comfy === 'starting' || comfy === 'unknown' ? COMFY_TEXT[comfy] : link?.detail ?? COMFY_TEXT[comfy]}>
          {fix && <Button kind="main" onClick={fix.run}>{fix.name}</Button>}</Step>
        <Step no={2} name={t('Add a model')} done={models} text={models ? t('ComfyUI has the files it needs')
          : !connected ? t('Anima or SDXL. Checked once ComfyUI is running')
            : found.length ? t('Found in ComfyUI: {files}', { files: items.filter((i) => found.includes(i.id)).map((i) => i.action!.value.split(/[\\/]/).at(-1)).join(', ') })
              : t('Anima needs three files. One SDXL checkpoint is enough too')}>
          {found.length ? <Button kind={kind(connected)} onClick={() => void useFoundModels(found)}>{t('Use these files')}</Button>
            : <Button kind={kind(connected)} onClick={() => goToSetting('comfy')}>{t('Show files')}</Button>}</Step>
        <Step no={3} name={t('Add your first character')} done={!empty} text={t('From an image made with ComfyUI, from a LoRA, or from a model alone')}><NewCharacterButton main={connected && models} /></Step>
        <Step no={4} name={t('Connect an AI agent')} text={t('Optional. An agent such as Claude can generate for you')}><Button onClick={() => goToSetting('llm')}>{t('Show how')}</Button></Step>
      </ol>
      <footer>{empty && <LinkButton onClick={() => goToSetting('backup')}>{t('Restore from a backup')}</LinkButton>}<span className="spacer" /><LinkButton onClick={() => useSetup.setState({ over: true })}>{t('Hide this list')}</LinkButton></footer>
    </section>
  )
}
