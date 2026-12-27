import { useEffect, useLayoutEffect, useMemo, useState, type KeyboardEvent, type ReactNode, type Ref } from 'react'
import { useSize } from './hooks'
import { visibleRange, visibleScroll, offsets } from './virtual'

/** Vertical virtual list. Rows get their position as a style; the title above can be sticky. */
export function VirtualList({ sizes, draw, show, top = 0, titleSize = 0, title, className, boxRef, onKeyDown, ...access }: {
  sizes: readonly number[]
  draw: (i: number, top: number) => ReactNode
  /** This row is kept in view */
  show?: number
  /** Height of everything sticky at the top */
  top?: number
  /** Space the title takes before the rows */
  titleSize?: number
  title?: (scroll: number, offset: readonly number[]) => ReactNode
  className?: string
  boxRef?: Ref<HTMLDivElement>
  onKeyDown?: (e: KeyboardEvent<HTMLDivElement>) => void
  onFocus?: () => void
  role?: string
  tabIndex?: number
  'aria-label'?: string
  'aria-multiselectable'?: boolean
  'aria-activedescendant'?: string
}) {
  const [box, size] = useSize<HTMLDivElement>()
  const [scroll, setScroll] = useState(0)
  const offset = useMemo(() => offsets(sizes), [sizes])
  const [first, last] = visibleRange(offset, scroll, size.h)

  useLayoutEffect(() => {
    if (typeof boxRef === 'function') boxRef(box.current)
    else if (boxRef) boxRef.current = box.current
  }, [box, boxRef])
  useEffect(() => {
    const el = box.current
    if (!el || show === undefined || show < 0 || show >= sizes.length || !size.h) return
    el.scrollTop = visibleScroll(offset, show, el.scrollTop - titleSize, size.h, top) + titleSize
  // Scrolls only when the target changes, not when the list is refreshed.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, size.h > 0, sizes.length > (show ?? 0)])

  return (
    <div className={className} ref={box} onScroll={(e) => setScroll(e.currentTarget.scrollTop)} onKeyDown={onKeyDown} {...access}>
      {title?.(scroll, offset)}
      <div style={{ height: offset[offset.length - 1], position: 'relative' }}>
        {Array.from({ length: last - first }, (_, n) => draw(first + n, offset[first + n]))}
      </div>
    </div>
  )
}
