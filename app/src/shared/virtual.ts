// Virtual list math: only the visible range is drawn.

/** Start positions from sizes; the last item is the total length. */
export function offsets(sizes: readonly number[]): number[] {
  const o = [0]
  for (const b of sizes) o.push(o[o.length - 1] + b)
  return o
}

/** The item that contains the location (binary search). */
export function at(offset: readonly number[], location: number): number {
  let left = 0
  let right = Math.max(0, offset.length - 2)
  while (left < right) {
    const middle = (left + right + 1) >> 1
    if (offset[middle] <= location) left = middle
    else right = middle - 1
  }
  return left
}

/** [first, last): visible items plus a margin. */
export function visibleRange(offset: readonly number[], scroll: number, size: number, margin = 200): [number, number] {
  const counts = offset.length - 1
  if (counts <= 0 || size <= 0) return [0, 0]
  return [at(offset, Math.max(0, scroll - margin)), Math.min(counts, at(offset, scroll + size + margin) + 1)]
}

/** The nearest scroll that shows the item. top: space taken by the sticky title */
export function visibleScroll(offset: readonly number[], i: number, scroll: number, size: number, top = 0): number {
  if (offset[i] < scroll + top) return offset[i] - top
  if (offset[i + 1] > scroll + size) return offset[i + 1] - size
  return scroll
}
