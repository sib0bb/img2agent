import { beforeEach, describe, expect, it } from 'vitest'
import type { JobSummary, Character, Variant } from '../../src/api/types'
import { innerPath } from '../../src/settings/Folders'
import { listRows, computeSelection, jumpToTyped } from '../../src/state/characterScreen'
import { read, persist } from '../../src/state/persistent'
import { comfyChanged, readStatus, useEngine } from '../../src/state/engine'
import { jobEvent, itemEvent, useJobs } from '../../src/state/jobs'
import { EMPTY_CUSTOM, setupRequest, customCount, putPrompt, promptRows, totalImages, useStudio } from '../../src/state/studio'
import { noteRows } from '../../src/shared/LoraNote'
import { guessFromName } from '../../src/characters/NewCharacter'
import { bulkRequest } from '../../src/characters/BulkEdit'
import { toAddText } from '../../src/studio/promptFile'

const variant = (id: string, p: Partial<Variant> = {}) => ({ id, name: 'Base', full_name: id, problems: [], loras: [], ...p }) as unknown as Variant
const k = (name: string, series: string, p: Partial<Character> = {}) => ({ id: name, name, series, favorite: false, image_count: 0, last_generation: null, variants: [variant(name)], ...p }) as unknown as Character
const names = (l: ReturnType<typeof listRows>) => l.map((s) => s.kind === 'title' ? `# ${s.series} ${s.count}` : s.k.name)

describe('character list', () => {
  const list = [k('Alice 10', 'B', { image_count: 5 }), k('Alice 2', 'B', { favorite: true }), k('Émile', 'A', { image_count: 9 }), k('Zoe', '')]
  const e = { query: '', filter: 'all', series: '', sort: 'series', decreasing: false } as const
  it('groups by series, those without one last', () => expect(names(listRows(list, e))).toEqual(['# A 1', 'Émile', '# B 2', 'Alice 2', 'Alice 10', '# No series 1', 'Zoe']))
  it('sorts and filters', () => {
    expect(names(listRows(list, { ...e, sort: 'image', decreasing: true }))).toEqual(['Émile', 'Alice 10', 'Alice 2', 'Zoe'])
    expect(names(listRows(list, { ...e, sort: 'name', query: 'ali' }))).toEqual(['Alice 2', 'Alice 10'])
    expect(names(listRows(list, { ...e, sort: 'name', filter: 'favorite' }))).toEqual(['Alice 2'])
  })
  it('selection', () => {
    const order = ['a', 'b', 'c', 'd']
    expect(computeSelection(order, ['c'], 'a', { range: true })).toEqual(['c', 'a', 'b'])
    expect(computeSelection(order, ['c', 'a', 'b'], 'd', { range: true })).toEqual(['c', 'd'])
    expect(computeSelection(order, ['a', 'b'], 'a', { toggle: true })).toEqual(['b'])
    expect(computeSelection(order, ['a', 'b'], 'd', {})).toEqual(['d'])
  })
  it('jumps to typed text', () => expect(jumpToTyped(list, 'emi')?.name).toBe('Émile'))
})

describe('generation request', () => {
  const s = { prompt: 'a\n# comment\n\nb', rows: true, count: 2, extras: [], custom: EMPTY_CUSTOM }
  it('sends no empty settings', () => expect(setupRequest(s, { id: 'v' })).toMatchObject({ characters: ['v'], overrides: null, seed: null, count: 2 }))
  it('counts the total and the custom settings', () => {
    expect(promptRows(s.prompt)).toEqual(['a', 'b'])
    expect(totalImages({ ...s, extras: ['x', 'y'] })).toBe(12)
    expect(customCount({ ...s, custom: { ...EMPTY_CUSTOM, width: 1, height: 1, seed: 0 } })).toBe(3)
  })
  it('settings of one character do not reach extra characters', () => {
    const custom = { ...EMPTY_CUSTOM, steps: 12, base: 'identity', lora: { 1: 0.5 } }
    expect(setupRequest({ ...s, custom }, { id: 'v' }).overrides).toEqual({ steps: 12, base_prompt: 'identity', lora_strength: { 1: 0.5 } })
    expect(setupRequest({ ...s, custom, extras: ['x', 'v'] }, { id: 'v' })).toMatchObject({ characters: ['v', 'x'], overrides: { steps: 12 } })
  })
  it('a replaced prompt is not lost', () => {
    useStudio.setState({ prompt: 'a long text typed by hand', lastPrompts: [] })
    putPrompt('new')
    expect(useStudio.getState()).toMatchObject({ prompt: 'new', lastPrompts: [{ text: 'a long text typed by hand' }] })
  })
  it('text from a file goes below what was typed', () => {
    expect(toAddText(' ', ['a', 'b'])).toBe('a\nb')
    expect(toAddText('x', ['a'])).toBe('\na')
  })
})

describe('ComfyUI status', () => {
  it('an event during a request is not overwritten by the older reply', async () => {
    const comfy = (status: 'open' | 'unknown') => ({ status, message: '', address: '', gpu: '' })
    const original = globalThis.fetch
    let answer: (y: Response) => void = () => undefined
    globalThis.fetch = () => new Promise((r) => { answer = r })
    const question = readStatus()
    comfyChanged(comfy('open'))
    answer(Response.json({ comfy: comfy('unknown'), warnings: [], news: '' }))
    await question
    globalThis.fetch = original
    expect(useEngine.getState().comfy.status).toBe('open')
  })
})

describe('jobs', () => {
  const job = (id: string, p: Partial<JobSummary> = {}) => ({ id, kind: 'generation', source: 'user', status: 'finished', created: 1, total: 1, completed: 1, ...p }) as unknown as JobSummary
  beforeEach(() => useJobs.setState(useJobs.getInitialState(), true))
  it('a finished job enters only matching filters, in order of time', () => {
    useJobs.setState({ summaries: { old: job('old', { created: 1 }), new: job('new', { created: 9 }) }, pages: { all: { ids: ['new', 'old'], end: true }, user: { ids: [], end: true } } })
    jobEvent(job('llm', { created: 5, source: 'llm:Claude' }))
    jobEvent(job('grid', { created: 6, kind: 'grid' }))
    expect(useJobs.getState().pages).toEqual({ all: { ids: ['new', 'llm', 'old'], end: true }, user: { ids: [], end: true } })
  })
  it('the card follows events at once', () => {
    jobEvent(job('a', { status: 'running' }))
    expect(useJobs.getState().queue.running?.id).toBe('a')
    useJobs.setState({ details: { a: { ...job('a'), contact: [], items: [{ no: 1, status: 'running', image: '' }] } as never } })
    itemEvent({ job_id: 'a', no: 1, status: 'finished', image: 'A.png', seed: 5 })
    expect(useJobs.getState().details.a.items[0]).toMatchObject({ image: 'A.png', seed: 5, status: 'finished' })
    jobEvent(job('a'))
    expect(useJobs.getState().queue.running).toBeNull()
  })
})

describe('text parsing', () => {
  it('LoRA note', () => {
    expect(noteRows('https://a.b/1\nCANON OUTFIT: blue coat, hat\n(large x:1.2), y\n\nWarning: https://c.d')).toEqual([
      { label: '', text: 'https://a.b/1', address: 'https://a.b/1' }, { label: 'CANON OUTFIT', text: 'blue coat, hat' }, { label: '', text: '(large x:1.2), y' }, { label: 'Warning', text: 'https://c.d', address: 'https://c.d' }])
  })
  it('character name from a file name', () => {
    expect(['alice_anima-000012.safetensors', 'Alice (Anima)_00031_FAV.png', 'star_light-lora_v2.safetensors', '2B.safetensors', 'alice_00004_.png'].map(guessFromName)).toEqual(['Alice', 'Alice', 'Star Light', '2B', 'Alice'])
  })
  it('path of a folder inside the LoRA folder', () => {
    expect(innerPath('C:\\ComfyUI\\models/loras\\', 'c:\\comfyui\\models\\loras\\LoRA Test')).toBe('LoRA Test')
    expect(innerPath('C:\\loras', 'C:\\loras2\\x')).toBeUndefined()
    expect(innerPath('C:\\loras', 'C:\\loras')).toBeUndefined()
  })
  it('a bulk request carries only what was filled in', () => {
    const empty = { model: '', size: '', sampler: '', scheduler: '', baseOperation: 'add', base: '', find: '', replacement: '', negative: '', lora: '', loraName: 'character' } as const
    expect(bulkRequest(empty, ['a'])).toBeUndefined()
    expect(bulkRequest({ ...empty, lora: 'strength' }, ['a'])).toBeUndefined()
    expect(bulkRequest({ ...empty, size: '832×1216', cfg: 1.2, baseOperation: 'find', find: 'x' }, ['a'])).toEqual({ variants: ['a'], width: 832, height: 1216, cfg: 1.2, base: { operation: 'find', find: 'x', replacement: '' } })
  })
})

it('a stored value is read back, undefined deletes it', async () => {
  persist('x', () => ({ a: 1 }))
  await new Promise((r) => setTimeout(r, 300))
  expect(read('x')).toEqual({ a: 1 })
  persist('x', () => undefined)
  await new Promise((r) => setTimeout(r, 300))
  expect(read('x')).toBeUndefined()
})
