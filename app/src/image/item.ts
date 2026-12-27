// Common shape of every image on screen, whether from a job, the output folder (gallery) or a grid cell.
// Thumbnails, strip, tiles, grid and viewer only know this.
import { inputUrl, imageUrl, type ThumbSize } from '../api/client'
import type { Output, JobDetail, JobItem, Uploaded } from '../api/types'
import { t } from '../i18n'

export interface ImageItem {
  /** Unique in the list */
  key: string
  /** Name in the engine, used by every action */
  image: string
  /** Cache suffix: tells apart a file generated again under the same name */
  variant: string | number
  width: number
  height: number
  prompt: string
  seed: number | null
  variant_id: string
  upscale: boolean
  /** The "before" of a before/after comparison */
  input: string
  job_id?: string
  /** Short text in the thumbnail corner (upscale factor) */
  badge?: string
  /** Image outside the output folder (dataset image); a thumbnail when size is given */
  address?: (size?: ThumbSize) => string
}

const DEFAULT = { width: 832, height: 1216 }

export const isFavorite = (image: string) => /FAV\.\w+$/.test(image)
export const itemKey = (job_id: string, no: number) => `${job_id}/${no}`

export function itemFromJob(job: Pick<JobDetail, 'id' | 'kind'>, o: JobItem): ImageItem {
  return {
    key: itemKey(job.id, o.no), image: o.image, variant: itemKey(job.id, o.no), width: o.width ?? DEFAULT.width,
    height: o.height ?? DEFAULT.height, prompt: job.kind === 'upscale' ? o.label : o.prompt || o.final_prompt, seed: o.seed,
    variant_id: o.variant_id, upscale: job.kind === 'upscale', input: job.kind === 'upscale' ? o.input : '', job_id: job.id,
    badge: job.kind === 'upscale' ? o.character.split(' ').pop() : undefined,
  }
}

export const itemFromOutput = (c: Output): ImageItem => ({
  key: c.image, image: c.image, variant: c.time, width: c.width ?? DEFAULT.width, height: c.height ?? DEFAULT.height,
  prompt: c.prompt, seed: c.seed, variant_id: c.variant_id, upscale: c.upscale, input: '',
  badge: c.upscale ? t('Upscale') : undefined,
})

export const itemFromUpload = (y: Uploaded): ImageItem => ({
  key: y.image, image: y.image, variant: '', width: y.width, height: y.height, prompt: y.name, seed: null, variant_id: '', upscale: false, input: y.image,
})

export const thumbUrl = (o: ImageItem, size: ThumbSize) => o.address?.(size) ?? imageUrl(o.image, o.variant, size)
export const fullAddress = (o: ImageItem) => o.address?.() ?? imageUrl(o.image, o.variant)
export const beforeUrl = (o: ImageItem) => inputUrl(o.input)

/** Large preview: the original file at normal sizes, a reduced one for very large upscales. */
export const sceneUrl = (o: ImageItem) => o.width * o.height > 2.6e6 ? thumbUrl(o, 1536) : fullAddress(o)

/** Thumbnail size that is enough for this height on screen, including display scaling. */
export function thumbSize(longEdge: number): ThumbSize {
  const pixels = longEdge * (globalThis.devicePixelRatio || 1)
  return ([128, 256, 512, 1024] as const).find((b) => b >= pixels * 0.95) ?? 1536
}
