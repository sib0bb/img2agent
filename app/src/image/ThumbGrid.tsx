// Virtual image tiles of equal height, for thousands of images in the output folder (gallery).
import { useEffect, useLayoutEffect, useMemo, type RefObject } from 'react'
import { VirtualList } from '../shared/VirtualList'
import { useSize } from '../shared/hooks'
import { Thumb, type ThumbEvents } from './Thumb'
import type { ImageItem } from './item'

export interface TilesRow { first: number; ratios: number[]; size: number }

/** Splits images into rows by their ratio; every full row fills the width. */
export function tilesLayout(ratios: readonly number[], width: number, targetSize: number, gap: number): TilesRow[] {
  const rows: TilesRow[] = []
  let first = 0
  let total = 0
  ratios.forEach((ratio, i) => {
    total += ratio
    const count = i - first + 1
    const size = (width - gap * (count - 1)) / total
    if (size > targetSize && i < ratios.length - 1) return
    rows.push({ first, ratios: ratios.slice(first, i + 1), size: Math.floor(Math.min(size, targetSize)) })
    first = i + 1
    total = 0
  })
  return rows
}

const GAP = 6
/** Side margins and scrollbar of .tiles-list */
const EDGE = 36

export function ThumbGrid({ items, selected, size = 220, onNearEnd, rowRef, boxRef, ...event }: {
  items: ImageItem[]; selected?: string; size?: number
  /** The next page can be requested */
  onNearEnd?: () => void
  /** Layout, for moving up and down */
  rowRef?: RefObject<TilesRow[]>
  /** The scrolling box */
  boxRef?: RefObject<HTMLDivElement | null>
} & ThumbEvents) {
  const [box, { w }] = useSize<HTMLDivElement>()
  const rows = useMemo(() => w ? tilesLayout(items.map((o) => o.width / o.height), w - EDGE, size, GAP) : [], [items, w, size])
  useLayoutEffect(() => { if (rowRef) rowRef.current = rows }, [rowRef, rows])
  const order = selected === undefined ? -1 : items.findIndex((o) => o.key === selected)
  const show = order < 0 ? undefined : rows.findIndex((s) => order >= s.first && order < s.first + s.ratios.length)
  const sizes = useMemo(() => rows.map((s) => s.size + GAP), [rows])
  return (
    <div className="tiles" ref={box}>
      <VirtualList className="tiles-list" sizes={sizes} show={show} boxRef={boxRef} draw={(i, top) => {
        const s = rows[i]
        return (
          <div key={i} className="tiles-row" style={{ top: top, height: s.size }}>
            {i === rows.length - 1 && onNearEnd && <LastMark call={onNearEnd} items={items} />}
            {s.ratios.map((ratio, n) => {
              const o = items[s.first + n]
              return <Thumb key={o.key} item={o} selected={o.key === selected} sidebar={Math.max(s.size, s.size * ratio)} style={{ width: s.size * ratio, height: s.size }} {...event} />
            })}
          </div>
        )
      }} />
    </div>
  )
}

/** Asks again when the list changes: the last row of a new filter may be visible in the same place. */
function LastMark({ call, items }: { call: () => void; items: ImageItem[] }) {
  useEffect(() => { call() }, [call, items])
  return null
}
