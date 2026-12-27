// PNG and .txt files dropped on or pasted into the prompt box.
import { api } from '../api/client'
import type { PromptDraft } from '../api/types'
import { notify, attempt } from '../state/notification'
import { activeVariant, findCharacter, useCharacters } from '../state/characters'
import { selectCharacter, changeCustom, selectedCharacter, useStudio } from '../state/studio'
import { writeText } from '../shared/PromptField'
import { t } from '../i18n'

export const isPromptFile = (f: File) => /\.(png|txt)$/i.test(f.name)

/** The text to append: starts on a new line when the box is not empty. */
export function toAddText(inBox: string, incoming: string[]): string {
  const text = incoming.join('\n')
  if (!inBox.trim()) return text
  return (inBox.endsWith('\n') ? '' : '\n') + text
}

/** Writes the scene part, without the character's base prompt. The browser's own undo keeps working. */
export async function promptFromFiles(files: File[], box: HTMLTextAreaElement): Promise<void> {
  const available = files.filter(isPromptFile)
  if (!available.length) { notify(t('Only PNG and .txt files can be dropped here.'), { error: true }); return }
  const drafts: PromptDraft[] = []
  for (const f of available) {
    const draft = await attempt(async () => api('POST /draft', { query: { name: f.name }, body: await f.arrayBuffer() }))
    if (draft) drafts.push(draft)
  }
  const texts = drafts.map((d) => d.prompt.trim() || d.full_prompt.trim()).filter(Boolean)
  if (!texts.length) return
  const empty = !box.value.trim()
  const text = toAddText(box.value, texts)
  writeText(box, empty ? 0 : box.value.length, box.value.length, text)
  const maxRow = box.value.trim().includes('\n')
  if (maxRow && !useStudio.getState().rows) useStudio.setState({ rows: true })
  tellResult(drafts, maxRow)
}

function tellResult(drafts: PromptDraft[], maxRow: boolean): void {
  if (drafts.length > 1 || !drafts[0]) { notify(t('Prompts taken from {n} files. Each line is generated separately', { n: drafts.length })); return }
  const [draft] = drafts
  const { list, currentVariant } = useCharacters.getState()
  const current = selectedCharacter(useStudio.getState().characterId)
  const other = !current || !draft.characters.includes(current.id) ? findCharacter(list, draft.characters[0]) : undefined
  if (other) { notify(t('Prompt taken. This image was made with {name}', { name: other.name }), { action: { name: t('Switch to {name}', { name: other.name }), run: () => selectCharacter(other.id, draft.variants[0]) } }); return }
  if (draft.family && current && activeVariant(current, currentVariant).family !== draft.family) { notify(t('Prompt taken. This image was made with {family}, which may need a different prompt style', { family: draft.family === 'sdxl' ? 'SDXL' : 'Anima' })); return }
  notify(maxRow ? t('Prompt taken. Each line is generated separately') : t('Prompt taken'), draft.seed === null ? {} : { action: { name: t('Use its seed too'), run: () => changeCustom({ seed: draft.seed! }) } })
}
