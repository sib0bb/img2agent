import { memo, useState, type CSSProperties, type MouseEvent } from 'react'
import { ImageOff, Star } from 'lucide-react'
import { cx } from '../shared/format'
import { thumbUrl, thumbSize, isFavorite, type ImageItem } from './item'

/** Thumbnail (WebP). A quiet icon stays in place of a deleted file. */
export const Thumbnail = memo(function Thumbnail({ item, sidebar, alt = '' }: { item: ImageItem; sidebar: number; alt?: string }) {
  const address = thumbUrl(item, thumbSize(sidebar))
  const [broken, setBroken] = useState('')
  if (broken === address) return <span className="no-picture"><ImageOff size={16} strokeWidth={1.5} /></span>
  return <img src={address} alt={alt} draggable={false} decoding="async" onError={() => setBroken(address)} />
}, (a, b) => a.item.image === b.item.image && a.item.variant === b.item.variant && a.sidebar === b.sidebar)

export interface ThumbEvents {
  onSelect: (o: ImageItem) => void
  onOpen: (o: ImageItem) => void
  onMenu: (e: MouseEvent, o: ImageItem) => void
}

/** Shared by the strip and the tiles. Click selects, double-click enlarges, right-click opens actions. */
export const Thumb = memo(function Thumb({ item, selected, style, sidebar, ...event }: { item: ImageItem; selected?: boolean; style?: CSSProperties; sidebar: number } & ThumbEvents) {
  return (
    <button type="button" className={cx('small', selected && 'selected')} style={style} aria-label={item.prompt || item.image} aria-pressed={selected}
      onClick={() => event.onSelect(item)} onDoubleClick={() => event.onOpen(item)} onContextMenu={(e) => event.onMenu(e, item)}>
      <Thumbnail item={item} sidebar={sidebar} />
      {isFavorite(item.image) && <Star size={12} className="favorite-mark" fill="currentColor" />}
      {item.badge && <em>{item.badge}</em>}
    </button>
  )
})
