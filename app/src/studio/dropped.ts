// Images that come from outside: dropped and pasted ones take the same path.
import { create } from 'zustand'
import { api } from '../api/client'
import { attempt } from '../state/notification'
import { itemFromUpload, type ImageItem } from '../image/item'
import { showMenu, type Anchor } from '../shared/Layer'
import { promptFromFiles, isPromptFile } from './promptFile'
import { t } from '../i18n'

/** The images the upscale popover is open for */
export const useDropped = create<{ dropped?: { items: ImageItem[]; anchor: Anchor } }>()(() => ({}))

export async function takeForUpscale(files: File[], anchor: Anchor): Promise<void> {
  const items = await attempt(() => Promise.all(files.map(async (f) => itemFromUpload(await api('POST /upload', { query: { name: f.name }, body: await f.arrayBuffer() })))))
  if (items) useDropped.setState({ dropped: { items, anchor } })
}

const isImage = (f: File) => f.type.startsWith('image/') || /\.(png|jpe?g|webp)$/i.test(f.name)

/** Ctrl+V: asks what to do with an image; a .txt becomes the prompt. Returns false if no file was pasted. */
export function paste(e: ClipboardEvent): boolean {
  const files = [...e.clipboardData?.files ?? []]
  if (!files.length) return false
  e.preventDefault()
  const box = document.querySelector<HTMLTextAreaElement>('[data-prompt]')
  const images = files.filter(isImage)
  if (!images.length) { if (box) void promptFromFiles(files, box); return true }
  const scene = document.querySelector('.scene')!.getBoundingClientRect()
  const anchor = { x: scene.left + scene.width / 2 - 110, y: scene.top + scene.height / 3, w: 0, h: 0 }
  showMenu(anchor, [
    ...(box && files.some(isPromptFile) ? [{ name: t('Use its prompt'), run: () => void promptFromFiles(files, box) }] : []),
    { name: t('Upscale'), run: () => void takeForUpscale(images, { ...anchor, x: anchor.x - 56 }) },
  ])
  return true
}
