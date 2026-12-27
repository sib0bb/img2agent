// The Studio form and the image it shows. Everything typed is still there after a restart.
import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { Overrides, JobSummary, PlanSummary, Variant, GenerationRequest } from '../api/types'
import type { ImageItem } from '../image/item'
import { focusPrompt } from '../shared/focus'
import { goToArea } from './ui'
import { notify, attempt, notifyError } from './notification'
import { readDetail, queueMessage, useJobs, type Who } from './jobs'
import { activeVariant, findCharacter, used, findVariant, selectVariant, variantCharacter, useCharacters } from './characters'
import { makePersistent } from './persistent'
import { t } from '../i18n'

/** For this generation only; an empty field means the variant's own setting. */
export interface CustomSetting {
  width?: number
  height?: number
  steps?: number
  cfg?: number
  seed?: number
  negative: string
  /** Empty: the variant's base prompt */
  base: string
  /** Number in the chain → strength */
  lora: Record<string, number>
}

export interface LastPrompt { text: string; rows: boolean }

interface Studio {
  characterId?: string
  prompt: string
  /** Each line is its own prompt */
  rows: boolean
  count: number
  custom: CustomSetting
  /** Variants also generated with the same prompt */
  extras: string[]
  lastPrompts: LastPrompt[]
  who: Who
  /** The image shown. live: the running job is being watched */
  selected?: { job_id: string; no: number }
  live: boolean
  /** Jobs started here, watched when they begin; dropped when another image is opened */
  follow: string[]
  /** The dismissed "images missing" card */
  hiddenMissing: string
  sending: boolean
}

export const EMPTY_CUSTOM: CustomSetting = { negative: '', base: '', lora: {} }
const LAST_PROMPT_COUNT = 20

export const useStudio = create<Studio>()(() => ({
  prompt: '', rows: false, count: 1, custom: EMPTY_CUSTOM, extras: [], lastPrompts: [], who: 'all', live: false, follow: [], hiddenMissing: '', sending: false,
}))
makePersistent('studio', useStudio, ({ characterId, prompt, rows, count, custom, extras, lastPrompts, who, hiddenMissing }) =>
  ({ characterId, prompt, rows, count, custom, extras, lastPrompts, who, hiddenMissing }))

export const changeCustom = (p: Partial<CustomSetting>) => useStudio.setState((s) => ({ custom: { ...s.custom, ...p } }))

// --- Selectors ---

/** The selected character; if deleted or never chosen, the first favorite in the list. */
export function selectedCharacter(characterId: string | undefined) {
  const { list } = useCharacters.getState()
  return findCharacter(list, characterId) ?? list?.find((k) => k.favorite) ?? list?.[0]
}

/** Comments and empty lines are not prompts. */
export const promptRows = (text: string) => text.split('\n').filter((l) => l.trim() && !l.trim().startsWith('#'))

export const totalImages = (s: Pick<Studio, 'prompt' | 'rows' | 'count' | 'extras'>) =>
  s.count * (1 + s.extras.length) * (s.rows ? Math.max(1, promptRows(s.prompt).length) : 1)

export function customCount(s: Pick<Studio, 'custom' | 'extras' | 'rows'>): number {
  const { custom: o } = s
  return [o.width, o.steps, o.cfg, o.seed, o.negative.trim() || undefined, o.base.trim() || undefined,
    Object.keys(o.lora).length || undefined, s.extras.length || undefined, s.rows || undefined].filter((x) => x !== undefined).length
}

export function setupRequest(s: Pick<Studio, 'prompt' | 'rows' | 'count' | 'extras' | 'custom'>, variant: Pick<Variant, 'id'>): GenerationRequest {
  const { custom: o } = s
  const overrides: Overrides = {}
  if (o.width && o.height) { overrides.width = o.width; overrides.height = o.height }
  if (o.steps !== undefined) overrides.steps = o.steps
  if (o.cfg !== undefined) overrides.cfg = o.cfg
  // Base prompt and LoRA numbers belong to one character; extra characters must not get them.
  if (!s.extras.length && o.base.trim()) overrides.base_prompt = o.base.trim()
  if (!s.extras.length && Object.keys(o.lora).length) overrides.lora_strength = o.lora
  return {
    characters: [variant.id, ...s.extras.filter((x) => x !== variant.id)], prompt: s.prompt, rows: s.rows, count: s.count,
    seed: o.seed ?? null, negative_add: o.negative, overrides: Object.keys(overrides).length ? overrides : null,
  }
}

function currentRequest(): GenerationRequest | undefined {
  const s = useStudio.getState()
  const k = selectedCharacter(s.characterId)
  if (!k) { notify(t('Choose a character first.'), { error: true }); return undefined }
  // A deleted extra character must not break the request.
  const { list, currentVariant } = useCharacters.getState()
  return setupRequest({ ...s, extras: s.extras.filter((id) => findVariant(list, id)) }, activeVariant(k, currentVariant))
}

// --- Actions ---

export function selectCharacter(characterId: string, variantId?: string): void {
  const s = useStudio.getState()
  if (variantId) selectVariant(characterId, variantId)
  if (characterId !== s.characterId || variantId) {
    // Temporary settings of the character are not carried to the next one; those of the scene are.
    useStudio.setState({ characterId, custom: { ...s.custom, base: '', lora: {} }, extras: s.extras.filter((x) => variantCharacter(useCharacters.getState().list, x)?.id !== characterId) })
  }
  used(characterId)
}

export function generateWithCharacter(characterId: string, variantId?: string): void {
  selectCharacter(characterId, variantId)
  goToArea('studio')
  focusPrompt()
}

const promptRecord = (list: LastPrompt[], text: string, rows: boolean) => !text.trim() ? list
  : [{ text, rows }, ...list.filter((p) => p.text.trim() !== text.trim())].slice(0, LAST_PROMPT_COUNT)

/** Replaces the prompt; the old text stays under "Recent prompts". */
export function putPrompt(text: string, rows = false): void {
  useStudio.setState((s) => ({ prompt: text, rows, lastPrompts: promptRecord(s.lastPrompts, s.prompt, s.rows) }))
}

export async function generate(): Promise<void> {
  const body = currentRequest()
  if (!body || useStudio.getState().sending) return
  useStudio.setState({ sending: true })
  try {
    const { job } = await api('POST /generate', { body })
    const s = useStudio.getState()
    useStudio.setState({ lastPrompts: promptRecord(s.lastPrompts, s.prompt, s.rows) })
    const k = selectedCharacter(s.characterId)
    if (k) used(k.id)
    if (job) started(job)
  } catch (error) { notifyError(error) } finally { useStudio.setState({ sending: false }) }
}

/** A job started here is watched at once; if another job is running, the user is told it was queued. */
export function started(starting: JobSummary): void {
  const job_id = starting.id
  const { queue, summaries } = useJobs.getState()
  const waitingFor = queue.running && queue.running.id !== job_id
  const job = summaries[job_id] ?? starting          // its event may arrive after the reply
  if (job.status === 'finished' || job.status === 'stopped') { void showEnd(job_id); return }
  if (waitingFor) queueMessage(job)
  useStudio.setState((s) => ({ follow: [...s.follow, job_id], live: s.live || !waitingFor }))
}

/** A short job that finished before the reply: nothing to watch, show the result. */
async function showEnd(job_id: string): Promise<void> {
  const last = (await readDetail(job_id, true))?.items.findLast((o) => o.status === 'finished')
  if (last) selectImage(job_id, last.no)
}

/** Dry run: shows the same plan as the real generation. */
export async function readPlan(signal: AbortSignal): Promise<PlanSummary | ApiError | undefined> {
  const body = currentRequest()
  if (!body) return undefined
  try { return (await api('POST /generate', { body: { ...body, dry_run: true }, signal })).plan ?? undefined } catch (error) {
    if (error instanceof ApiError) return error
    if (!signal.aborted) notifyError(error)
    return undefined
  }
}

/** Brings the character, scene, seed and settings of the image to the form, so generating gives the same image. */
export async function moveToStudio(o: ImageItem): Promise<void> {
  const b = await attempt(() => api('GET /image-info', { query: { image: o.image } }))
  if (!b) return
  const { list } = useCharacters.getState()
  const k = variantCharacter(list, b.variant_id)
  const variant = findVariant(list, b.variant_id)
  if (k) selectCharacter(k.id, b.variant_id)
  putPrompt(b.extra || b.prompt)
  const custom: CustomSetting = { ...EMPTY_CUSTOM, seed: b.seed ?? undefined }
  if (variant && !b.upscale) {
    if (b.width && b.height && (b.width !== variant.width || b.height !== variant.height)) { custom.width = b.width; custom.height = b.height }
    if (b.steps !== null && b.steps !== variant.steps) custom.steps = b.steps
    if (b.cfg !== null && b.cfg !== variant.cfg) custom.cfg = b.cfg
  }
  useStudio.setState({ custom, count: 1, extras: [] })
  goToArea('studio')
  if (!k) notify(t('The character of this image is not in your list. Only the prompt and seed were taken.'))
}

export function useSeed(o: ImageItem): void {
  if (o.seed === null) return
  changeCustom({ seed: o.seed })
  notify(t('Seed {seed} locked', { seed: o.seed }), { action: { name: t('Undo'), run: () => changeCustom({ seed: undefined }) } })
}

export function selectImage(job_id: string, no: number): void {
  useStudio.setState({ selected: { job_id, no }, live: false, follow: [] })
}

/** The last finished image of the running job stays selected, and remains on screen when the job ends. */
useJobs.subscribe((s, before) => {
  const job = s.queue.running
  if (job && job.id !== before.queue.running?.id) {
    void readDetail(job.id)
    // The user's own job is watched when its turn comes; an agent job does not take over the screen.
    useStudio.setState(({ follow }) => ({ live: follow.includes(job.id) }))
  }
  if (!useStudio.getState().live) return
  const watched = job ?? before.queue.running
  if (!watched) return
  const last = s.details[watched.id]?.items.findLast((o) => o.status === 'finished')
  if (last) useStudio.setState({ selected: { job_id: watched.id, no: last.no } })
  if (!job) useStudio.setState({ live: false })
})
