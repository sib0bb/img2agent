// The selection collected with "Add to test". Lab starts from it.
import { create } from 'zustand'
import { api } from '../api/client'
import type { ImageItem } from '../image/item'
import { useLab } from '../lab/state'
import { goToArea } from './ui'
import { notify, attempt } from './notification'
import { makePersistent } from './persistent'
import { t, tn } from '../i18n'

export interface SelectedPrompt { prompt: string; seed: number | null; size: [number, number] | null; family: 'anima' | 'sdxl' }
interface TestSelection { variants: string[]; prompts: SelectedPrompt[] }

export const useTestSelection = create<TestSelection>()(() => ({ variants: [], prompts: [] }))
makePersistent('test-selection', useTestSelection, (s) => s)

const goTo = { name: t('Open Lab'), run: () => { useLab.setState({ mode: 'character' }); goToArea('lab') } }

export function addVariantsToTest(variants: string[]): void {
  const before = useTestSelection.getState().variants
  const all = [...new Set([...before, ...variants])]
  useTestSelection.setState({ variants: all })
  notify(all.length === before.length ? t('Already selected') : tn(all.length, 'Added to the test. {n} column selected', 'Added to the test. {n} columns selected'), { action: goTo })
}

/** The scene and seed become a row, the character a column. */
export async function addImageToTest(o: ImageItem): Promise<void> {
  const draft = await attempt(() => api('GET /draft', { query: { image: o.image } }))
  if (!draft) return
  useTestSelection.setState((s) => ({
    variants: o.variant_id ? [...new Set([...s.variants, o.variant_id])] : s.variants,
    prompts: s.prompts.some((p) => p.prompt === draft.prompt && p.seed === draft.seed) ? s.prompts
      : [...s.prompts, { prompt: draft.prompt, seed: draft.seed, size: o.upscale ? null : [o.width, o.height], family: draft.family === 'sdxl' ? 'sdxl' : 'anima' }],
  }))
  const s = useTestSelection.getState()
  notify(t('Added to the test. Prompts: {prompts}, columns: {columns}', { prompts: s.prompts.length, columns: s.variants.length }), { action: goTo })
}

export const clearTestSelection = () => useTestSelection.setState({ variants: [], prompts: [] })
