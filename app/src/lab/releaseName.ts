// Suggests a LoRA folder and a character name from the release name and the LoRAs already in the library.
import { fileName } from '../shared/format'

export const normalPath = (path: string) => path.replace(/\//g, '\\').toLowerCase()
const series = (name: string) => /^([^-]+)-/.exec(name.trim().toLowerCase())?.[1]
/** Model family and a first version say nothing about the character. */
const NOT_A_NAME = /^(anima|wai|sdxl|illustrious|v1)$/i
const capitalize = (part: string) => /^v\d+$/i.test(part) ? part.toLowerCase() : part.replace(/^\p{Ll}/u, (h) => h.toLocaleUpperCase('en'))

/** The folder holding most LoRAs with the same first name part; empty when there is none, so the user picks. */
export function guessFolder(name: string, loras: string[], folders: string[]): string {
  const prefix = series(name)
  if (!prefix) return ''
  const counts = new Map<string, number>()
  for (const l of loras) {
    const parts = l.replace(/\//g, '\\').split('\\')
    const folder = parts.slice(0, -1).join('\\')
    if (series(parts.at(-1)!) === prefix && folders.includes(folder)) counts.set(folder, (counts.get(folder) ?? 0) + 1)
  }
  return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] ?? ''
}

/** "series-alice-s1-anima-v2" → "Alice S1 v2" when other LoRAs start with "series-", otherwise "Series Alice S1 v2" */
export function releaseCharacter(file: string, loras: string[]): string {
  const name = file.trim()
  const prefix = series(name)
  const others = loras.map((l) => fileName(l).name).filter((l) => l.toLowerCase() !== name.toLowerCase())
  const parts = (prefix && others.some((l) => series(l) === prefix) ? name.slice(prefix.length + 1) : name).split(/[-_\s]+/)
  return parts.filter((part) => part && !NOT_A_NAME.test(part)).map(capitalize).join(' ')
}

/** The free name the engine offers in its hint. Found by the requested name, not by the sentence, so it works in every language. */
export function suggestedName(requested: string, hint: string): string | undefined {
  const base = requested.replace(/-v\d+$/, '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return requested ? new RegExp(`${base}(?:-v| )\\d+`).exec(hint)?.[0] : undefined
}
