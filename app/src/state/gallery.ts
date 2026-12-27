// Gallery: filters, images read page by page, selection. For the window only; agents have no access.
import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { GalleryFilters, EventMessage } from '../api/types'
import { itemFromOutput, type ImageItem } from '../image/item'
import { findImage, dateRange, type DateRange } from '../gallery/calc'
import { notifyError } from './notification'
import { makePersistent } from './persistent'
import { t } from '../i18n'

export type Kind = 'all' | 'upscale' | 'without_upscale' | 'no_save'
export interface Filter { search: string; favorite: boolean; character: string; variant: string; folder: string; date: DateRange; kind: Kind }
export const EMPTY_FILTER: Filter = { search: '', favorite: false, character: '', variant: '', folder: '', date: '', kind: 'all' }

const PAGE = 300
const MAX = 5000

interface Gallery {
  filter: Filter
  items: ImageItem[]
  /** undefined: not read yet */
  total?: number
  cursor: string
  selected?: string
  options?: GalleryFilters
  /** Such as a missing folder: shown in the middle of the screen */
  error?: { text: string; hint: string }
  /** The folder changed while scrolled down or in the viewer; waits so the list does not jump */
  news: boolean
  /** Target height of a grid row */
  size: number
}

export const useGallery = create<Gallery>()(() => ({ filter: EMPTY_FILTER, items: [], cursor: '', news: false, size: 220 }))
// Filters and search are not kept: searched words should not reach the disk.
makePersistent('gallery', useGallery, ({ size }) => ({ size }))

export const hasFilter = (s: Filter) => (Object.keys(EMPTY_FILTER) as (keyof Filter)[]).some((k) => k === 'search' ? !!s.search.trim() : s[k] !== EMPTY_FILTER[k])

function query({ search, favorite, character, variant, folder, date, kind }: Filter) {
  return {
    search: search.trim(), favorite: favorite || undefined, character: kind === 'no_save' ? '-' : character, variant: kind === 'no_save' ? '' : variant, folder,
    upscale: kind === 'upscale' ? true : kind === 'without_upscale' ? false : undefined, ...dateRange(date),
  }
}

let requestNo = 0
let pageLoading = false

/** Reads from the start. count: keep as many images as are on screen when refreshing. */
async function read(count = PAGE): Promise<void> {
  const no = ++requestNo
  pageLoading = false
  try {
    const [s, options] = await Promise.all([
      api('GET /gallery', { query: { ...query(useGallery.getState().filter), count: Math.min(MAX, Math.max(PAGE, count)) } }), api('GET /gallery/filters')])
    if (no !== requestNo) return
    const items = s.items.map(itemFromOutput)
    const { selected } = useGallery.getState()
    useGallery.setState({ items, total: s.total ?? items.length, cursor: s.cursor, options, news: false, error: undefined, selected: findImage(items, selected)?.key })
  } catch (h) {
    if (no !== requestNo) return
    useGallery.setState({ items: [], total: 0, cursor: '', selected: undefined, error: h instanceof ApiError ? { text: h.message, hint: h.hint } : { text: t('The gallery could not be read.'), hint: '' } })
  }
}

export const refreshGallery = () => read(useGallery.getState().items.length)

export function applyFilter(p: Partial<Filter>): void {
  useGallery.setState((s) => ({ filter: { ...s.filter, ...p } }))
  void read()
}

export async function hasMore(): Promise<void> {
  const { cursor, filter } = useGallery.getState()
  if (!cursor || pageLoading) return
  pageLoading = true
  const no = requestNo
  try {
    const s = await api('GET /gallery', { query: { ...query(filter), count: PAGE, cursor } })
    if (no !== requestNo) return
    // Marking a favorite renames the image; the same image must not appear twice.
    useGallery.setState((g) => { const known = new Set(g.items.map((o) => o.key)); return { items: [...g.items, ...s.items.map(itemFromOutput).filter((o) => !known.has(o.key))], cursor: s.cursor } })
  } catch (h) { if (no === requestNo) notifyError(h) } finally { if (no === requestNo) pageLoading = false }
}

export const selectFromGallery = (o: ImageItem | undefined) => useGallery.setState({ selected: o?.key })

/** Images moved or deleted outside the app; an "outputs" event follows if anything changed. */
export const scanFolder = () => void api('POST /outputs/scan').catch(() => undefined)

/** Events while the screen is open. Returns whether a change is waiting. */
export function galleryEvent(o: EventMessage): boolean {
  if (o.kind === 'favorite') {
    const { old, image } = o.data
    useGallery.setState((s) => ({
      items: s.items.some((x) => x.key === old) ? s.items.map((x) => x.key === old ? { ...x, key: image, image } : x) : s.items,
      selected: s.selected === old ? image : s.selected,
    }))
    return false
  }
  return o.kind === 'outputs' || (o.kind === 'item' && o.data.status === 'finished')
}
