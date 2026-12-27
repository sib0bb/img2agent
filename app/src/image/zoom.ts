// Zoom math of the viewer. The position is relative to the image size, so the same area stays on screen when the image
// or the window size changes.

/** scale 1 = fitted. x, y: offset of the image center, relative to the fitted image size. */
export interface Zoom { scale: number; x: number; y: number; one?: boolean }
export interface Size { w: number; h: number }
export interface Dot { x: number; y: number }

export const FIT: Zoom = { scale: 1, x: 0, y: 0 }
const MAX = 16

export const fit = (box: Size, image: Size) => Math.min(box.w / image.w, box.h / image.h)

/** The scale where 1 image pixel = 1 screen pixel. */
export const actualScale = (box: Size, image: Size, screenRatio: number) => 1 / (fit(box, image) * screenRatio)

export const realScale = (z: Zoom, box: Size, image: Size, screenRatio: number) =>
  z.one ? actualScale(box, image, screenRatio) : z.scale

/** An image that fits stays centered; a larger one never leaves a gap at its edge. */
function clamp(shift: number, scale: number, image: number, box: number): number {
  const overflow = Math.max(0, (image * scale - box) / 2) / image
  return Math.max(-overflow, Math.min(overflow, shift))
}

export function hold(z: Zoom, box: Size, image: Size, screenRatio: number): Zoom {
  const s = fit(box, image)
  const scale = realScale(z, box, image, screenRatio)
  return { ...z, x: clamp(z.x, scale, image.w * s, box.w), y: clamp(z.y, scale, image.h * s, box.h) }
}

/** cursor: pixels from the box center. The point under the cursor stays in place. */
export function zoomTo(z: Zoom, target: number, cursor: Dot, box: Size, image: Size, screenRatio: number, one = false): Zoom {
  const scale = one ? target : Math.max(1, Math.min(MAX, target))
  if (!one && scale <= 1.001) return FIT
  const s = fit(box, image)
  const k = scale / realScale(z, box, image, screenRatio)
  const px = cursor.x / (image.w * s)
  const py = cursor.y / (image.h * s)
  return hold({ scale, x: px - (px - z.x) * k, y: py - (py - z.y) * k, one: one || undefined }, box, image, screenRatio)
}

export function scrollTo(z: Zoom, diff: Dot, box: Size, image: Size, screenRatio: number): Zoom {
  const s = fit(box, image)
  return hold({ ...z, x: z.x + diff.x / (image.w * s), y: z.y + diff.y / (image.h * s) }, box, image, screenRatio)
}
