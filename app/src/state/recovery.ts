// Which record a draft from the last session belongs to. Keys are the useInstantText keys of the fields.
import { api } from '../api/client'
import type { Settings, EpochSetup, CharacterChanges, VariantChanges } from '../api/types'
import { openTraining, setMark, writeProject, readTestPrompts, writeTestPrompts, useLab } from '../lab/state'
import { goToSetting } from './ui'
import { openCharacter } from './characterScreen'
import { findCharacter, changeCharacter, findVariant, changeVariant, variantCharacter, selectVariant, useCharacters } from './characters'
import { writeSetting, useEngine } from './engine'
import type { Rescuer } from './drafts'
import { t } from '../i18n'

const VARIANT_FIELDS: Record<string, [keyof VariantChanges & ('base_prompt' | 'negative' | 'name' | 'full_name' | 'prefix'), string]> = {
  base: ['base_prompt', t('Base prompt')], negative: ['negative', t('Negative prompt')], variant: ['name', t('Variant name')], full: ['full_name', t('Full name')], prefix: ['prefix', t('File name')],
}
const CHARACTER_FIELDS: Record<string, [keyof CharacterChanges & ('name' | 'series' | 'note' | 'llm_note'), string]> = {
  name: ['name', t('Name')], series: ['series', t('Series')], note: ['note', t('Note')], llm: ['llm_note', t('Note for agents')],
}

export function rescuer(key: string): Rescuer | undefined {
  const [kind, ...left] = key.split(':')
  const id = left.join(':')
  const { list } = useCharacters.getState()
  if (kind in VARIANT_FIELDS) {
    const [field, name] = VARIANT_FIELDS[kind]
    const k = variantCharacter(list, id)
    return k && { name: () => `${k.name}, ${name}`, read: async () => findVariant(useCharacters.getState().list, id)?.[field] ?? undefined, write: (text) => changeVariant(id, { [field]: text }), show: () => { selectVariant(k.id, id); openCharacter(k.id) } }
  }
  const k = findCharacter(list, id)
  if (kind in CHARACTER_FIELDS && k) {
    const [field, name] = CHARACTER_FIELDS[kind]
    return { name: () => `${k.name}, ${name}`, read: async () => findCharacter(useCharacters.getState().list, id)?.[field], write: (text) => changeCharacter(id, { [field]: text }), show: () => openCharacter(id) }
  }
  if (kind === 'setting') {
    const field = id as keyof Settings
    return { name: () => t('Settings'), read: async () => { const d = useEngine.getState().settings?.[field]; return typeof d === 'string' ? d : undefined }, write: (text) => writeSetting({ [field]: text.trim() }), show: () => goToSetting(field.startsWith('comfy') ? 'comfy' : field.startsWith('backup') ? 'backup' : 'folders') }
  }
  if (kind === 'epoch-base' || kind === 'epoch-trigger' || kind === 'epoch-own') {
    const rows = (text: string) => text ? text.split('\n').map((prompt) => ({ prompt })) : []
    const body = (text: string): EpochSetup => kind === 'epoch-base' ? { base: text } : kind === 'epoch-trigger' ? { trigger: text } : { prompts: rows(text) }
    return {
      name: () => t('Epoch test'), show: () => openTraining(id), write: (text) => writeProject(id, body(text), true),
      read: async () => { const p = await api('GET /epoch/{project}', { path: { project: id } }); return kind === 'epoch-base' ? p.base : kind === 'epoch-trigger' ? p.trigger : p.prompts.map((x) => x.prompt).join('\n') },
    }
  }
  if (kind === 'note' && id.startsWith('e:')) {               // note:e:<project>:<column>
    const [project, ...column] = id.slice(2).split(':')
    const c = column.join(':')
    return { name: () => t('Epoch note'), show: () => openTraining(project), write: (text) => setMark(`e:${project}`, c, { note: text }, true),
      read: async () => (await api('GET /epoch/{project}', { path: { project } })).grid.columns.find((x) => x.key === c)?.note }
  }
  if (kind === 'test-name' || kind === 'test-prompt') {
    const field = kind === 'test-name' ? 'name' : 'prompt'
    const list = () => useLab.getState().testPrompts ?? []
    return { name: () => t('Test prompt'), write: (text) => writeTestPrompts(list().map((p) => String(p.id) === id ? { ...p, [field]: text } : p), true),
      read: async () => { await readTestPrompts(); return list().find((p) => String(p.id) === id)?.[field] } }
  }
  return undefined
}
