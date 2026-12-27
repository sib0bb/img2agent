// Decoded original images. An <img> decodes while shown and can flash empty; an ImageBitmap is ready and draws in the same
// frame. Memory is limited: the least recently viewed unused image is dropped.
import { useLayoutEffect, useReducer, useState } from 'react'

const LIMIT = 256 * 2 ** 20

interface Record { promise: Promise<void>; bitmap?: ImageBitmap; error: boolean; size: number; used_by: number }
const records = new Map<string, Record>()

const total = () => [...records.values()].reduce((t, k) => t + k.size, 0)

function prune(): void {
  let left = total()
  for (const [address, k] of records) {
    if (left <= LIMIT) return
    if (k.used_by || !k.bitmap) continue
    k.bitmap.close()
    records.delete(address)
    left -= k.size
  }
}

/** When the viewer closes, so memory is not held during generation. */
export function dropImages(): void {
  for (const [address, k] of records) {
    if (k.used_by || !k.bitmap) continue
    k.bitmap.close()
    records.delete(address)
  }
}

/** Also used for preloading; the most recently requested is dropped last. */
export function requestImage(address: string): Record {
  const old = records.get(address)
  if (old) { records.delete(address); records.set(address, old); return old }
  const k: Record = { promise: Promise.resolve(), error: false, size: 0, used_by: 0 }
  records.set(address, k)
  k.promise = (async () => {
    try {
      const reply = await fetch(address)
      if (!reply.ok) throw new Error(String(reply.status))
      k.bitmap = await createImageBitmap(await reply.blob())
      k.size = k.bitmap.width * k.bitmap.height * 4
      prune()
    } catch {
      k.error = true
      // Try again the next time it is viewed; the engine may have been disconnected.
      if (records.get(address) === k) records.delete(address)
    }
  })()
  return k
}

export function useImage(address: string | undefined): { bitmap?: ImageBitmap; error: boolean } {
  const [, refresh] = useReducer((n: number) => n + 1, 0)
  const [last, writeLast] = useState<{ address: string; k: Record }>()
  useLayoutEffect(() => {
    if (!address) return
    const k = requestImage(address)
    let valid = true
    k.used_by++
    writeLast({ address, k })
    if (!k.bitmap) void k.promise.then(() => { if (valid) refresh() })
    return () => { valid = false; k.used_by--; prune() }
  }, [address])
  // An image in memory is ready on the first draw; the previous image is never shown in place of a pending one.
  const k = address ? records.get(address) ?? (last?.address === address ? last.k : undefined) : undefined
  return { bitmap: k?.bitmap, error: !!k?.error }
}
