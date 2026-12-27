// Draws on exact screen pixels: at 1:1 every file pixel is one screen pixel, and downscaling uses high quality filtering.
import { useLayoutEffect, useRef } from 'react'
import { fit, type Size, type Zoom } from './zoom'

export function Canvas({ bitmap, image, box, place, scale, label }: {
  bitmap?: ImageBitmap
  /** Size used for layout, so both images of a before/after comparison line up */
  image: Size; box: Size; place: Zoom; scale: number; label?: string
}) {
  const element = useRef<HTMLCanvasElement>(null)
  // On every render: the new image and position reach the screen in the same React frame.
  useLayoutEffect(() => {
    const el = element.current!
    const dpr = devicePixelRatio
    const r = el.parentElement!.getBoundingClientRect()
    const w = Math.max(1, Math.round(r.width * dpr))
    const h = Math.max(1, Math.round(r.height * dpr))
    if (el.width !== w) el.width = w
    if (el.height !== h) el.height = h
    // Align the canvas when the pane is off the pixel grid (125% scaling); otherwise 1:1 is blurry.
    el.style.width = `${w / dpr}px`
    el.style.height = `${h / dpr}px`
    el.style.left = `${(Math.round(r.left * dpr) - r.left * dpr) / dpr}px`
    el.style.top = `${(Math.round(r.top * dpr) - r.top * dpr) / dpr}px`
    const c = el.getContext('2d')!
    c.clearRect(0, 0, w, h)
    if (!bitmap || !box.w) return
    const s = fit(box, image) * dpr
    const k = place.one ? 1 : s * scale
    const gw = image.w * k
    const gh = image.h * k
    c.imageSmoothingEnabled = !place.one || bitmap.width !== image.w
    c.imageSmoothingQuality = 'high'
    c.drawImage(bitmap, Math.round(w / 2 + place.x * image.w * s - gw / 2), Math.round(h / 2 + place.y * image.h * s - gh / 2), Math.round(gw), Math.round(gh))
  })
  return (
    <canvas ref={element} role="img" aria-label={label} data-ready={!!bitmap} data-file={bitmap ? `${bitmap.width}x${bitmap.height}` : undefined}
      data-place={`${scale.toFixed(4)} ${place.x.toFixed(4)} ${place.y.toFixed(4)}`} />
  )
}
