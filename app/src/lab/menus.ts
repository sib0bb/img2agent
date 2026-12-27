// Column and cell actions: context menus, and saving a column to a character.
import { ArrowUpRight, Check, Copy, Flag, FolderOpen, Plus, RotateCw, X } from 'lucide-react'
import { create } from 'zustand'
import { api } from '../api/client'
import type { Cell, ColumnInfo, ApplyColumn } from '../api/types'
import { notify, attempt } from '../state/notification'
import { undoAction, readCharacters, findVariant, variantCharacter, fullTitle, useCharacters } from '../state/characters'
import { openCharacter } from '../state/characterScreen'
import { generateWithCharacter } from '../state/studio'
import { t } from '../i18n'
import { imageMenu, copy } from '../image/Actions'
import type { ImageItem } from '../image/item'
import type { MenuItem } from '../shared/Layer'
import { changeMark, generateGrid } from './state'

/** Window that asks for a name or a note */
export const useColumnWindow = create<{ window?: { kind: 'note' | 'name'; id: string; c: ColumnInfo } }>()(() => ({}))

const hasVersion = (c: ColumnInfo) => typeof c.definition.variant_id === 'string'
const changed = (c: ColumnInfo) => !!c.definition.overrides
/** The column's character, such as "Alice Artstyle" */
export function columnCharacter(c: ColumnInfo): string {
  const { list } = useCharacters.getState()
  const variant = findVariant(list, String(c.definition.variant_id ?? ''))
  const k = variant && variantCharacter(list, variant.id)
  return k ? fullTitle(k, variant) : ''
}

export async function applyColumn(id: string, c: ColumnInfo, request: Omit<ApplyColumn, 'key'>): Promise<string | undefined> {
  const s = await attempt(() => api('POST /grids/{grid_id}/apply', { path: { grid_id: id }, body: { ...request, key: c.key } }))
  if (!s) return undefined
  await readCharacters([s.character_id])
  const name = useCharacters.getState().list?.find((k) => k.id === s.character_id)?.name ?? ''
  notify(!hasVersion(c) ? t('{name} added', { name }) : request.new ? t('New variant added to {name}', { name }) : t('{name} updated', { name: columnCharacter(c) }), undoAction(s.history))
  return s.character_id
}

/** What can be done with a column, most likely first. */
export function columnActions(id: string, c: ColumnInfo): { name: string; run: () => void }[] {
  if (c.reference || c.error || c.epoch !== null) return []
  const askName = () => useColumnWindow.setState({ window: { kind: 'name', id, c } })
  if (!hasVersion(c)) return [{ name: t('Save as a new character'), run: askName }]
  if (changed(c)) return [{ name: t('Apply to {name}', { name: columnCharacter(c) }), run: () => void applyColumn(id, c, {}) }, { name: t('Save as a new variant'), run: askName }]
  const variant = findVariant(useCharacters.getState().list, String(c.definition.variant_id))
  return variant ? [{ name: t('Generate with this character'), run: () => generateWithCharacter(variant.character_id, variant.id) }] : []
}

export function columnMenu(id: string, c: ColumnInfo): MenuItem[] {
  const actions = columnActions(id, c)
  const variant = hasVersion(c) ? findVariant(useCharacters.getState().list, String(c.definition.variant_id)) : undefined
  return [
    ...(c.reference ? [] : [
      { name: t('Finalist'), icon: c.status === 'finalist' ? Check : Flag, run: () => void changeMark(id, c.key, 'finalist') },
      { name: t('Eliminate'), icon: c.status === 'eliminated' ? Check : X, run: () => void changeMark(id, c.key, 'eliminated') },
      { name: c.note ? t('Edit note') : t('Add note'), run: () => useColumnWindow.setState({ window: { kind: 'note' as const, id, c } }) },
    ]),
    ...(actions.length ? ['-' as const, ...actions.map((e, i) => ({ ...e, icon: i ? Plus : ArrowUpRight }))] : []),
    ...(variant ? [{ name: t('Open character'), run: () => openCharacter(variant.character_id) }] : []),
  ]
}

export const refreshCell = (id: string, cells: Pick<Cell, 'column' | 'row'>[]) =>
  generateGrid(id, { refresh: true, cells: cells.map(({ column, row }) => ({ column, row })) })

/** Epoch test images do not belong to a character, so Studio actions are only in the other grids. */
export function cellMenu(id: string, h: Cell, o: ImageItem, close?: () => void): MenuItem[] {
  const refresh: MenuItem = { name: t('Generate this cell again'), icon: RotateCw, run: () => void refreshCell(id, [h]) }
  if (!id.startsWith('e:')) return [refresh, '-', ...imageMenu(o, close)]
  return [refresh, { name: t('Copy prompt'), icon: Copy, run: () => void copy(o.prompt, t('Prompt')) },
    '-', { name: t('Show in folder'), icon: FolderOpen, run: () => void attempt(() => api('POST /show-in-folder', { body: { place: 'image', name: o.image } })) }]
}
