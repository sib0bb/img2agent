import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { UndoResult, Character, CharacterChanges, Variant, VariantChanges } from '../api/types'
import { notify, attempt, notifyError } from './notification'
import { makePersistent } from './persistent'
import { language, t, tn } from '../i18n'

interface CharacterStore {
  /** undefined: not loaded yet */
  list?: Character[]
  /** The variant in use for each character, the same on every screen */
  currentVariant: Record<string, string>
  /** Recently used characters, newest first */
  lasts: string[]
}

export const useCharacters = create<CharacterStore>()(() => ({ currentVariant: {}, lasts: [] }))
makePersistent('characters', useCharacters, ({ currentVariant, lasts }) => ({ currentVariant, lasts }))

const LAST_COUNT = 12

// --- Selectors ---

export const findCharacter = (list: Character[] | undefined, id: string | undefined) => list?.find((k) => k.id === id)
export const variantCharacter = (list: Character[] | undefined, variantId: string | undefined) =>
  list?.find((k) => k.variants.some((s) => s.id === variantId))
export const findVariant = (list: Character[] | undefined, variantId: string | undefined): Variant | undefined =>
  variantCharacter(list, variantId)?.variants.find((s) => s.id === variantId)

export function activeVariant(k: Character, currentVariant: Record<string, string>): Variant {
  return k.variants.find((s) => s.id === currentVariant[k.id]) ?? k.variants.find((s) => s.id === k.default) ?? k.variants[0]
}

/** "Alice" or "Alice Artstyle" */
export const fullTitle = (k: Character, s: Variant) => s.name === 'Base' ? k.name : `${k.name} ${s.name}`

// --- Reading ---

export async function readCharacters(ids: string[] = []): Promise<void> {
  if (!ids.length || ids.length > 8 || !useCharacters.getState().list) {
    const list = await attempt(() => api('GET /characters'))
    if (list) useCharacters.setState({ list })
    return
  }
  const incoming = await Promise.all(ids.map(async (id) => {
    try { return { id, k: await api('GET /characters/{query}', { path: { query: id } }) } } catch (error) {
      if (error instanceof ApiError && error.status === 404) return { id, k: undefined }
      throw error
    }
  })).catch((error: unknown) => { notifyError(error); return [] })
  for (const { id, k } of incoming) place(id, k)
}

const sorter = new Intl.Collator(language(), { numeric: true })

function place(id: string, k: Character | undefined): void {
  useCharacters.setState((s) => {
    const left = (s.list ?? []).filter((x) => x.id !== id)
    if (k) {
      const place = left.findIndex((x) => sorter.compare(x.name, k.name) > 0)
      left.splice(place < 0 ? left.length : place, 0, k)
    }
    return { list: left }
  })
}

// --- Changing: saved at once, errors go to the caller ---

export async function changeVariant(id: string, changes: VariantChanges): Promise<Variant> {
  const fresh = await api('PATCH /variants/{variant_id}', { path: { variant_id: id }, body: changes })
  useCharacters.setState((s) => ({
    list: s.list?.map((k) => k.id === fresh.character_id
      // LoRA page links only come with a single character; keep them.
      ? { ...k, variants: k.variants.map((x) => x.id === id ? { ...fresh, loras: fresh.loras.map((l) => ({ ...l, link: l.link || (x.loras.find((e) => e.name === l.name)?.link ?? '') })) } : x) } : k),
  }))
  return fresh
}

export async function changeCharacter(id: string, changes: CharacterChanges): Promise<void> {
  place(id, await api('PATCH /characters/{character_id}', { path: { character_id: id }, body: changes }))
}

export const selectVariant = (characterId: string, variantId: string) =>
  useCharacters.setState((s) => ({ currentVariant: { ...s.currentVariant, [characterId]: variantId } }))

export const used = (characterId: string) =>
  useCharacters.setState((s) => ({ lasts: [characterId, ...s.lasts.filter((x) => x !== characterId)].slice(0, LAST_COUNT) }))

export const changeFavorite = (k: Character) => attempt(() => changeCharacter(k.id, { favorite: !k.favorite }))

export async function newVariant(source: Variant): Promise<void> {
  const fresh = await attempt(() => api('POST /variants', { body: { source: source.id } }))
  if (!fresh) return
  place(fresh.character.id, fresh.character)
  selectVariant(fresh.character.id, fresh.variant_id)
  notify(t('New variant created'), undoAction(fresh.history))
}

export async function deleteVariants(variants: Variant[], name: string): Promise<void> {
  const deleted = variants.length ? await attempt(() => api('POST /variants/delete', { body: { variants: variants.map((s) => s.id) } })) : undefined
  if (!deleted) return
  await readCharacters([...new Set(variants.map((s) => s.character_id))])
  notify(t('{name} deleted', { name }), undoAction(Number(deleted.id)))
}

export async function splitVariants(variants: Variant[], name = ''): Promise<string | undefined> {
  const fresh = await attempt(() => api('POST /characters/split', { body: { variants: variants.map((s) => s.id), name } }))
  if (!fresh) return undefined
  await readCharacters([fresh.character.id, ...new Set(variants.map((s) => s.character_id))])
  notify(t('{name} is now a separate character', { name: fresh.character.name }), undoAction(fresh.history))
  return fresh.character.id
}

export async function mergeCharacters(target: string, ids: string[]): Promise<boolean> {
  const s = await attempt(() => api('POST /characters/merge', { body: { target, characters: ids } }))
  if (!s) return false
  await readCharacters()
  notify(tn(ids.length, '{n} character merged into {name}', '{n} characters merged into {name}', { name: s.character.name }), undoAction(s.history))
  return true
}

/** "Undo" in a message reverts only that action, even if others followed. */
export const undoAction = (history: number) => history ? { action: { name: t('Undo'), run: () => void undone(() => api('POST /history/{record}/undo', { path: { record: history } }), false) } } : {}

const step = (forward: boolean) => undone(() => api(forward ? 'POST /history/redo' : 'POST /history/undo'), forward)
async function undone(job: () => Promise<UndoResult>, forward: boolean): Promise<void> {
  const s = await attempt(job)
  if (!s) return
  await readCharacters(s.characters)
  notify(forward ? t('Redone: {action}', { action: s.summary }) : t('Undone: {action}', { action: s.summary }), forward ? {} : { action: { name: t('Redo'), run: () => void redo() } })
}
export const undo = () => step(false)
export const redo = () => step(true)

/** Moved LoRA and model paths; an empty list means every record. */
export async function repairFiles(variants: string[] = []): Promise<void> {
  const s = await attempt(() => api('POST /characters/repair', { body: { variants } }))
  if (!s) return
  await readCharacters()
  if (s.fixed.length) notify(tn(s.fixed.length, '{n} file path repaired', '{n} file paths repaired'), { hint: s.left.length ? t('Not found: {files}', { files: s.left.join('; ') }) : '', ...undoAction(s.history) })
  else notify(t('No file could be repaired.'), { hint: s.left.join('; '), error: true })
}
