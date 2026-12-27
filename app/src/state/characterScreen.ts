// Filter, sorting and selection of the Characters screen.
import { create } from 'zustand'
import type { Character } from '../api/types'
import { simplify } from '../shared/format'
import { matchesCharacter } from '../shared/characterSearch'
import { goToArea } from './ui'
import { makePersistent } from './persistent'
import { language, t } from '../i18n'

export type Sort = 'series' | 'name' | 'variant' | 'image' | 'last' | 'favorite'
export type Filter = 'all' | 'favorite' | 'faulty'

interface CharacterScreen {
  query: string
  filter: Filter
  series: string
  family: '' | 'anima' | 'sdxl'
  sort: Sort
  decreasing: boolean
  /** In selection order; the first is the fixed end of a Shift range */
  selected: string[]
  /** Keyboard cursor */
  cursor: string
}

export const useCharacterScreen = create<CharacterScreen>()(() => ({ query: '', filter: 'all', series: '', family: '', sort: 'series', decreasing: false, selected: [], cursor: '' }))

export const NO_SERIES = t('No series')
/** NO_SERIES is translated text; this stands for it on disk, so that the filter survives a language change. */
const STORED_NO_SERIES = '\0'
makePersistent('character-screen', useCharacterScreen, ({ filter, series, family, sort, decreasing, selected, cursor }) =>
  ({ filter, series: series === NO_SERIES ? STORED_NO_SERIES : series, family, sort, decreasing, selected, cursor }))
if (useCharacterScreen.getState().series === STORED_NO_SERIES) useCharacterScreen.setState({ series: NO_SERIES })

export function openCharacter(id: string): void {
  useCharacterScreen.setState({ selected: [id], cursor: id, query: '', filter: 'all', series: '', family: '' })
  goToArea('characters')
}

export const seriesName = (k: Character) => k.series || NO_SERIES
export const isFaulty = (k: Character) => k.variants.some((s) => s.problems.length > 0)

const sorter = new Intl.Collator(language(), { numeric: true })
const COMPARE: Record<Exclude<Sort, 'series'>, (a: Character, b: Character) => number> = {
  name: (a, b) => sorter.compare(a.name, b.name),
  variant: (a, b) => a.variants.length - b.variants.length,
  image: (a, b) => a.image_count - b.image_count,
  last: (a, b) => (a.last_generation ?? 0) - (b.last_generation ?? 0),
  favorite: (a, b) => Number(b.favorite) - Number(a.favorite),
}

export type ListRow = { kind: 'title'; series: string; count: number } | { kind: 'character'; k: Character }

/** Filtered and sorted rows; sorting by series adds title rows. */
export function listRows(list: Character[], e: Pick<CharacterScreen, 'query' | 'filter' | 'series' | 'sort' | 'decreasing'> & Partial<Pick<CharacterScreen, 'family'>>): ListRow[] {
  const left = list.filter((k) => (e.filter === 'all' || (e.filter === 'favorite' ? k.favorite : isFaulty(k)))
    && (!e.series || seriesName(k) === e.series) && (!e.family || k.variants.some((s) => s.family === e.family)) && (!e.query.trim() || matchesCharacter(k, e.query)))
  if (e.sort !== 'series') {
    const f = COMPARE[e.sort]
    const direction = e.decreasing ? -1 : 1
    return left.sort((a, b) => direction * f(a, b) || sorter.compare(a.name, b.name)).map((k) => ({ kind: 'character', k }))
  }
  const groups = Map.groupBy(left, seriesName)
  return [...groups].sort(([a], [b]) => Number(a === NO_SERIES) - Number(b === NO_SERIES) || sorter.compare(a, b))
    .flatMap(([series, ks]): ListRow[] => [{ kind: 'title', series, count: ks.length }, ...ks.sort(COMPARE.name).map((k): ListRow => ({ kind: 'character', k }))])
}

/** Selection by click and arrow keys. range: Shift, toggle: Ctrl. */
export function computeSelection(order: string[], selected: string[], target: string, modifiers: { range?: boolean; toggle?: boolean }): string[] {
  if (modifiers.toggle) return selected.includes(target) ? selected.filter((x) => x !== target) : [...selected, target]
  const fixed = selected[0]
  const a = order.indexOf(fixed)
  const b = order.indexOf(target)
  if (!modifiers.range || a < 0 || b < 0) return [target]
  return [fixed, ...order.slice(Math.min(a, b), Math.max(a, b) + 1).filter((x) => x !== fixed)]
}

/** Type to jump: the first character whose name starts with the text. */
export function jumpToTyped(list: Character[], written: string): Character | undefined {
  const q = simplify(written).trimStart()
  return q ? list.find((k) => simplify(k.name).startsWith(q)) : undefined
}
