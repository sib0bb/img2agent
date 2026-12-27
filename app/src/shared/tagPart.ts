// Danbooru tag completion: the part left of the cursor and what replaces it.
export interface Part { press: number; last: number; text: string }

const MAX_WORDS = 3

/** The part between commas at the cursor. No suggestions inside a sentence (over three words) or for under two letters. */
export function findPart(text: string, cursor: number): Part | undefined {
  const previous = Math.max(text.lastIndexOf(',', cursor - 1), text.lastIndexOf('\n', cursor - 1)) + 1
  const rowHead = text.lastIndexOf('\n', cursor - 1) + 1
  const row = text.slice(rowHead, cursor)
  if (row.trimStart().startsWith('#') || row.includes('|||')) return undefined
  let press = previous
  while (press < cursor && /[\s([{]/.test(text[press]) && !(text[press] === '(' && text[press - 1] === '\\')) press++
  const part = text.slice(press, cursor)
  if (part.trim().length < 2 || part.trim().split(/\s+/).length > MAX_WORDS || /[:)\]}]$/.test(part)) return undefined
  // With the cursor inside a word the rest of that word is replaced too; the following words are kept.
  const after = /^[^\s,)\]}:]*/.exec(text.slice(cursor))![0]
  return { press, last: cursor + after.length, text: part }
}

/** The text to insert and where the replaced range ends. Text on the right is kept, unless it is the end of the chosen tag
 * ("look¦ at viewer" -> looking at viewer). A comma is added if none follows. */
export function writeTag(text: string, part: Part, tag: string): { last: number; text: string } {
  const left = /^[^,\n)\]}:]*/.exec(text.slice(part.last))![0].trimEnd()
  const last = left.trim() && tag.toLowerCase().endsWith(` ${left.trim().toLowerCase()}`) ? part.last + left.length : part.last
  const resume = text.slice(last)
  return { last, text: /^\s*[,)\]}:]/.test(resume) ? tag : /^[^\S\n]/.test(resume) ? `${tag},` : `${tag}, ` }
}
