import type { Character } from '../api/types'
import { matches, simplify } from './format'

/** Searches name, series and variant names. */
export const matchesCharacter = (k: Character, query: string) => matches(query, k.name, k.series, ...k.variants.map((s) => `${s.name} ${s.full_name}`))

/** Names that start with the query come first. */
export function searchCharacter(list: Character[], query: string): Character[] {
  const q = simplify(query.trim())
  const score = (k: Character) => simplify(k.name).startsWith(q) ? 1 : 0
  return list.filter((k) => matchesCharacter(k, query)).sort((a, b) => score(b) - score(a))
}
