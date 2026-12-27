import { useState } from 'react'
import type { Character } from '../api/types'
import { useCharacterScreen } from '../state/characterScreen'
import { mergeCharacters } from '../state/characters'
import { t, tn } from '../i18n'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { Window } from '../shared/Layer'

/** Collects the variants under one character; workflows and file names stay the same. */
export function Merge({ characters, onClose }: { characters: Character[]; onClose: () => void }) {
  const [target, setTarget] = useState(characters[0]?.id ?? '')
  const variantCount = characters.reduce((n, k) => n + k.variants.length, 0)
  async function merge() {
    if (!await mergeCharacters(target, characters.map((k) => k.id))) return
    useCharacterScreen.setState({ selected: [target], cursor: target })
    onClose()
  }
  return (
    <Window name={t('Merge')} onClose={onClose} width={420}>
      <h2>{t('Which character should keep the variants?')}</h2>
      <div className="selection-list" role="radiogroup" aria-label={t('Target character')}>
        {characters.map((k) => <button key={k.id} type="button" role="radio" aria-checked={k.id === target} data-first-focus={k.id === target ? '' : undefined} className={cx(k.id === target && 'selected')} onClick={() => setTarget(k.id)}><b>{k.name}</b><small>{k.variants.map((s) => s.name).join(', ')}</small></button>)}
      </div>
      <footer><Button onClick={onClose}>{t('Cancel')}</Button><Button kind="main" onClick={() => void merge()}>{tn(variantCount, 'Merge {n} variant', 'Merge {n} variants')}</Button></footer>
    </Window>
  )
}
