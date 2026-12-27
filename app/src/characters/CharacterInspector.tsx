import { AlertTriangle, FlaskConical, MoreHorizontal, Play, Star } from 'lucide-react'
import { useEffect } from 'react'
import type { Character } from '../api/types'
import { activeVariant, repairFiles, changeFavorite, changeCharacter, readCharacters, changeVariant, useCharacters } from '../state/characters'
import { addVariantsToTest } from '../state/lab'
import { generateWithCharacter } from '../state/studio'
import { t, tn } from '../i18n'
import { LinkButton, Section, Button, Row } from '../shared/Controls'
import { CharacterName, CharacterText } from '../shared/CharacterField'
import { VariantMenu } from '../shared/CharacterPicker'
import { openMenu } from '../shared/Layer'
import { LoraChain } from '../shared/LoraChain'
import { VariantSettings } from '../shared/VariantSettings'
import { History } from './History'
import { characterMenu } from './operations'
import { seriesName } from '../state/characterScreen'

export function CharacterInspector({ character: k }: { character: Character }) {
  const variant = useCharacters((s) => activeVariant(k, s.currentVariant))
  const save = (d: Parameters<typeof changeVariant>[1]) => changeVariant(variant.id, d)
  // Page links only come when a single character is read.
  useEffect(() => { void readCharacters([k.id]) }, [k.id])
  const fixable = variant.problems.some((s) => s.suggestion)
  const repair = () => void repairFiles(k.variants.map((s) => s.id))
  return (
    <div className="inspector-inner">
      <div className="inspector-body">
        <div className="identity">
          <div><CharacterName className="large-name" label={t('Character name')} storeKey={`name:${k.id}`} saved={k.name} save={(name) => changeCharacter(k.id, { name })} /><VariantMenu character={k} manage />
            <Button icon={Star} fullIcon={k.favorite} className={k.favorite ? 'favorite' : ''} hint={k.favorite ? t('Remove from favorites') : t('Add to favorites')} onClick={() => void changeFavorite(k)} /></div>
          <small>{[seriesName(k), tn(variant.image_count, '{n} image', '{n} images'), variant.family === 'sdxl' && 'SDXL'].filter(Boolean).join(', ')}</small>
        </div>
        <div className="character-actions">
          <Button kind="main" icon={Play} onClick={() => generateWithCharacter(k.id)}>{t('Generate')}</Button><Button icon={FlaskConical} onClick={() => addVariantsToTest([variant.id])}>{t('Add to test')}</Button>
          <Button icon={MoreHorizontal} hint={t('More')} onClick={(e) => openMenu(e, characterMenu(k).slice(2))} />
        </div>
        {variant.problems.filter((s) => s.kind === 'model').map((s) => <p key={s.name} className="row-warning"><AlertTriangle size={14} /><span title={s.name}>{t('The model file is missing')}</span>{fixable && <LinkButton onClick={repair}>{t('Fix')}</LinkButton>}</p>)}
        {variant.warnings.map((u) => <p key={u} className="row-warning"><AlertTriangle size={14} /><span>{u}</span></p>)}
        {/* Keyed so that unsaved text does not carry over to another variant */}
        <div key={variant.id}>
          <Section name={t('Settings')} storeKey="character-settings"><VariantSettings variant={variant} save={save} /></Section>
          <Section name={t('LoRA chain')}><LoraChain variant={variant} save={save} repair={repair} /></Section>
          <Section name={t('Prompts')}>
            <CharacterText label={t('Base prompt')} row={5} storeKey={`base:${variant.id}`} saved={variant.base_prompt} save={(base_prompt) => save({ base_prompt })} />
            {variant.negative !== null && <CharacterText label={t('Negative')} row={3} storeKey={`negative:${variant.id}`} saved={variant.negative} save={(negative) => save({ negative })} />}
          </Section>
          <Section name={t('Names and note')} open={false}>
            <div>
              <Row name={t('Variant name')}><CharacterName label={t('Variant name')} storeKey={`variant:${variant.id}`} saved={variant.name} save={(name) => save({ name })} /></Row>
              <Row name={t('Full name')}><CharacterName label={t('Full name')} storeKey={`full:${variant.id}`} saved={variant.full_name} save={(full_name) => save({ full_name })} /></Row>
              <Row name={t('File name')}><CharacterName label={t('File name')} storeKey={`prefix:${variant.id}`} saved={variant.prefix} save={(prefix) => save({ prefix })} /></Row>
              <Row name={t('Series')}><CharacterName label={t('Series')} storeKey={`series:${k.id}`} saved={k.series} save={(series) => changeCharacter(k.id, { series })} /></Row>
            </div>
            <CharacterText label={t('Note')} row={3} storeKey={`note:${k.id}`} saved={k.note} save={(note) => changeCharacter(k.id, { note })} />
          </Section>
          <Section name={t('Note for the AI agent')} open={false}>
            <CharacterText label={t('Note for the AI agent')} row={6} storeKey={`llm:${k.id}`} saved={k.llm_note} save={(llm_note) => changeCharacter(k.id, { llm_note })} />
          </Section>
        </div>
        <Section name={t('History')}><History characterId={k.id} /></Section>
      </div>
    </div>
  )
}
