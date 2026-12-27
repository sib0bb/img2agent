// Where the data folder is: location.json in the profile, else Documents. A missing folder is never silently replaced by an empty one.
import { existsSync, mkdirSync, readdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const NAME = 'img2agent'
const file = (profile: string) => path.join(profile, 'location.json')
export const hasData = (folder: string) => existsSync(path.join(folder, 'data'))

/** root: ready. missing: saved but not there. Neither: first start. */
export function findLocation(profile: string, documents: string): { root?: string; missing?: string } {
  let saved: unknown
  try { saved = (JSON.parse(readFileSync(file(profile), 'utf8')) as { data?: unknown }).data } catch { /* not chosen yet */ }
  if (typeof saved === 'string' && path.isAbsolute(saved)) return existsSync(saved) ? { root: saved } : { missing: saved }
  const fallback = path.join(documents, NAME)
  return existsSync(fallback) ? { root: fallback } : {}
}

export function writeLocation(profile: string, data: string): void {
  mkdirSync(profile, { recursive: true })
  writeFileSync(file(profile) + '.new', JSON.stringify({ data }))
  renameSync(file(profile) + '.new', file(profile))
}

/** The selected folder if it holds the data or is empty; otherwise "img2agent" inside it. */
export function chosenRoot(selected: string): string {
  if (hasData(selected) || !existsSync(selected) || !readdirSync(selected).length) return selected
  return path.join(selected, NAME)
}
