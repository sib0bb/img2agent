import { Copy, FlaskConical, FolderSearch, Merge, Play, Star, Trash2 } from 'lucide-react'
import type { Character } from '../api/types'
import { openCharacter, isFaulty, useCharacterScreen } from '../state/characterScreen'
import { activeVariant, repairFiles, changeFavorite, findCharacter, deleteVariants, fullTitle, useCharacters, newVariant } from '../state/characters'
import { addVariantsToTest } from '../state/lab'
import { generateWithCharacter } from '../state/studio'
import { t, tn } from '../i18n'
import type { MenuItem } from '../shared/Layer'

const current = (k: Character) => activeVariant(k, useCharacters.getState().currentVariant)

export function characterMenu(k: Character): MenuItem[] {
  const variant = current(k)
  return [
    { name: t('Generate with this character'), icon: Play, shortcut: 'Enter', run: () => generateWithCharacter(k.id) },
    { name: t('Add to test'), icon: FlaskConical, run: () => addVariantsToTest([variant.id]) },
    { name: k.favorite ? t('Remove from favorites') : t('Add to favorites'), icon: Star, run: () => void changeFavorite(k) }, '-',
    { name: t('Open character'), run: () => openCharacter(k.id) },
    { name: t('New variant'), icon: Copy, shortcut: 'Ctrl D', run: () => void newVariant(variant) },
    ...(isFaulty(k) ? [{ name: t('Find moved files'), icon: FolderSearch, run: () => void repairFiles(k.variants.map((s) => s.id)) }] : []), '-',
    ...(k.variants.length > 1 ? [{ name: t('Delete variant {name}', { name: variant.name }), icon: Trash2, danger: true, run: () => void deleteVariants([variant], fullTitle(k, variant)) }] : []),
    { name: k.variants.length > 1 ? t('Delete all variants') : t('Delete'), icon: Trash2, shortcut: 'Del', danger: true, run: () => void deleteVariants(k.variants, k.name) },
  ]
}

export const selectedCharacters = (): Character[] => {
  const { list } = useCharacters.getState()
  return useCharacterScreen.getState().selected.flatMap((id) => findCharacter(list, id) ?? [])
}

export async function deleteSelected(): Promise<void> {
  const ks = selectedCharacters()
  if (!ks.length) return
  await deleteVariants(ks.flatMap((k) => k.variants), ks.length === 1 ? ks[0].name : tn(ks.length, '{n} character', '{n} characters'))
  useCharacterScreen.setState({ selected: [] })
}

export const multiMenu = (merge: () => void): MenuItem[] => {
  const ks = selectedCharacters()
  return [
    { name: t('Add to test'), icon: FlaskConical, run: () => addVariantsToTest(ks.map((k) => current(k).id)) },
    { name: t('Merge into one character'), icon: Merge, run: merge }, '-',
    { name: tn(ks.length, 'Delete {n} character', 'Delete {n} characters'), icon: Trash2, shortcut: 'Del', danger: true, run: () => void deleteSelected() },
  ]
}
