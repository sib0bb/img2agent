// Lab store: the open epoch test and grids. The view sent by the engine is the only truth; a change shows at once
// and reaches the engine in order.
import { create } from 'zustand'
import { api, ApiError } from '../api/client'
import type { EpochSetup, EpochProject, Events, ColumnMark, Grid, SaveGrid, GenerateGrid, TestPrompt } from '../api/types'
import { goToArea } from '../state/ui'
import { notify, attempt, notifyError } from '../state/notification'
import { useJobs } from '../state/jobs'
import { makePersistent } from '../state/persistent'
import { t } from '../i18n'
import type { View } from '../image/Viewer'

export type Mode = 'epoch' | GridMode
export type GridMode = 'character' | 'setting'
export type FocusRequest = { kind: 'review'; grid: string; view: View; column?: string; row?: string; original?: boolean; fullScreen: boolean } | { kind: 'blind'; project: string }

interface LabStatus {
  mode: Mode
  /** Open training (project id) */
  training?: string
  /** Open grid per kind */
  currentGrid: Partial<Record<GridMode, string>>
  eliminatedColumns: boolean
  flipped: boolean
  projects: Record<string, EpochProject>
  grids: Record<string, Grid>
  /** Grids whose creation the engine has not confirmed yet */
  creating: Partial<Record<GridMode, { definition: SaveGrid; fresh: boolean; request: Promise<Grid | undefined> }>>
  /** Grids in the engine, newest first; undefined: not asked yet */
  gridList?: { id: string; kind: GridMode; cell: number }[]
  testPrompts?: TestPrompt[]
  focus?: FocusRequest
}

export const useLab = create<LabStatus>()(() => ({ mode: 'epoch', currentGrid: {}, eliminatedColumns: true, flipped: false, projects: {}, grids: {}, creating: {} }))
makePersistent('lab', useLab, ({ mode, training, currentGrid, eliminatedColumns }) => ({ mode, training, currentGrid, eliminatedColumns }))

const store = useLab
export const projectGrid = (project: string) => `e:${project}`
/** The grid with this id; an epoch test's grid is inside its project. */
export const findGrid = (s: LabStatus, id: string): Grid | undefined => id.startsWith('e:') ? s.projects[id.slice(2)]?.grid : s.grids[id]

export function openTraining(training: string): void {
  store.setState({ mode: 'epoch', training })
  goToArea('lab')
}

/** The grid of a job, opened from the queue or a notification */
export async function openGrid(id: string): Promise<void> {
  if (id.startsWith('e:')) { openTraining(id.slice(2)); return }
  const t = await attempt(() => api('GET /grids/{grid_id}', { path: { grid_id: id } }))
  if (!t || t.kind === 'epoch') return
  const mode = t.kind
  store.setState((s) => ({ mode, currentGrid: { ...s.currentGrid, [mode]: id }, grids: { ...s.grids, [id]: t } }))
  goToArea('lab')
}

// --- Reading and ordered writing ---

/** Requests for the same record run in order, and only the last reply is shown, so an earlier reply cannot undo a newer change.
 * rethrow: the caller gets the error; text fields keep what could not be saved as a draft. */
const orders = new Map<string, { chain: Promise<unknown>; last: number }>()
async function sequential<T>(key: string, job: () => Promise<T>, put: (t: T) => void, broke?: () => void, rethrow = false): Promise<T | undefined> {
  const s = orders.get(key) ?? { chain: Promise.resolve(), last: 0 }
  orders.set(key, s)
  const no = ++s.last
  const request = s.chain.then(job)
  s.chain = request.catch(() => undefined)
  try {
    const t = await request
    if (no === s.last) put(t)
    return t
  } catch (error) {
    if (no === s.last) broke?.()
    if (rethrow) throw error
    notifyError(error)
    return undefined
  }
}

/** Resolves once every change sent so far for this record has been answered. */
export const written = (key: string): Promise<unknown> => orders.get(key)?.chain ?? Promise.resolve()

/** The same for every record; quitting waits for it, so that a mark set just before is not lost. */
export const allWritten = (): Promise<unknown> => Promise.all([...orders.values()].map((o) => o.chain))

const putProject = (p: EpochProject) => store.setState((s) => ({ projects: { ...s.projects, [p.id]: p } }))
const putGrid = (t: Grid) => store.setState((s) => ({ grids: { ...s.grids, [t.id]: t } }))
const requestProject = (project: string) => api('GET /epoch/{project}', { path: { project } })

export async function readProject(project: string): Promise<void> {
  try { await sequential(project, () => requestProject(project), putProject) } catch (error) { notifyError(error) }
}
export async function readGrid(id: string): Promise<void> {
  if (id.startsWith('e:')) return readProject(id.slice(2))
  await sequential(id, async () => {
    try { return await api('GET /grids/{grid_id}', { path: { grid_id: id } }) } catch (error) {
      if (error instanceof ApiError && error.status === 404) { void readGridList(); return undefined }
      throw error
    }
  }, (t) => { if (t) putGrid(t) })
}

export async function readGridList(): Promise<void> {
  const l = await attempt(() => api('GET /grids'))
  if (!l) return
  store.setState((s) => {
    const currentGrid: LabStatus['currentGrid'] = {}
    for (const kind of ['character', 'setting'] as const) {
      const present = l.filter((t) => t.kind === kind)
      currentGrid[kind] = present.find((t) => t.id === s.currentGrid[kind])?.id ?? present[0]?.id
    }
    return { gridList: l, currentGrid }
  })
}

export async function readTestPrompts(): Promise<void> {
  const l = await attempt(() => api('GET /test-prompts'))
  if (l) store.setState({ testPrompts: l })
}
export async function writeTestPrompts(list: TestPrompt[], rethrow = false): Promise<TestPrompt[] | undefined> {
  store.setState({ testPrompts: list })
  return sequential('test-prompts', () => api('PUT /test-prompts', { body: { prompts: list } }), (l) => store.setState({ testPrompts: l }), () => void readTestPrompts(), rethrow)
}

// --- Changes ---

/** Shown at once; the grid and counts come with the engine's reply. */
export async function writeProject(project: string, body: EpochSetup, rethrow = false): Promise<EpochProject | undefined> {
  const { new_seed: _, extras: _e, references: _r, ...now } = body
  store.setState((s) => s.projects[project] ? { projects: { ...s.projects, [project]: { ...s.projects[project], ...Object.fromEntries(Object.entries(now).filter(([, d]) => d !== null)) } as EpochProject } } : s)
  return sequential(project, () => api('PATCH /epoch/{project}', { path: { project }, body }), putProject, () => void readProject(project), rethrow)
}

export const EMPTY_GRID: SaveGrid = { columns: [], rows: [], test_prompts: [], sweep: null }

/** fresh: a separate test; the current grid becomes the previous one. Changes made while a grid is being created are shown at once
 * and the last one is sent when the grid exists, so two quick clicks do not make two grids. */
export async function writeGrid(mode: GridMode, definition: SaveGrid, fresh = false, rethrow = false): Promise<Grid | undefined> {
  const creating = fresh ? undefined : store.getState().creating[mode]
  if (creating) {
    store.setState((s) => ({ creating: { ...s.creating, [mode]: { ...creating, definition } } }))
    const made = await creating.request.catch(() => undefined)
    // A later change replaced this one.
    if (made && store.getState().grids[made.id]?.definition !== definition) return made
    return writeGrid(mode, definition, !made && creating.fresh, rethrow)
  }
  const id = fresh ? undefined : store.getState().currentGrid[mode]
  if (id && store.getState().grids[id]) {
    store.setState((s) => ({ grids: { ...s.grids, [id]: { ...s.grids[id], definition } } }))
    return sequential(id, () => api('PUT /grids/{grid_id}', { path: { grid_id: id }, body: definition }), putGrid, () => void readGrid(id), rethrow)
  }
  const setup = () => api('POST /grids', { body: { ...definition, kind: mode } })
  const request = (rethrow ? setup() : attempt(setup)).then((t) => {
    if (t) {
      const now = store.getState().creating[mode]
      const changed = now?.request === request && now.definition !== definition
      store.setState((s) => ({ currentGrid: { ...s.currentGrid, [mode]: t.id }, grids: { ...s.grids, [t.id]: changed ? { ...t, definition: now.definition } : t } }))
    }
    return t
  }).finally(() => store.setState((s) => s.creating[mode]?.request === request ? { creating: { ...s.creating, [mode]: undefined } } : s))
  store.setState((s) => ({ creating: { ...s.creating, [mode]: { definition, fresh, request } } }))
  const t = await request
  if (!t) return undefined
  await readGridList()
  return t
}

export async function setMark(id: string, key: string, changes: ColumnMark, rethrow = false): Promise<void> {
  const process = (t: Grid): Grid => ({ ...t, columns: t.columns.map((c) => c.key !== key ? c
    : { ...c, status: changes.status ?? c.status, note: changes.note ?? c.note }) })
  store.setState((s) => !findGrid(s, id) ? s : id.startsWith('e:')
    ? { projects: { ...s.projects, [id.slice(2)]: { ...s.projects[id.slice(2)], grid: process(s.projects[id.slice(2)].grid) } } }
    : { grids: { ...s.grids, [id]: process(s.grids[id]) } })
  await sequential(id.replace(/^e:/, ''), () => api('PATCH /grids/{grid_id}/column', { path: { grid_id: id }, query: { key }, body: changes }), () => undefined, () => void readGrid(id), rethrow)
}

/** Clears the mark when it is already set; returns the text to show. */
export function changeMark(id: string, key: string, status: 'finalist' | 'eliminated'): string {
  const c = findGrid(store.getState(), id)?.columns.find((x) => x.key === key)
  if (!c || c.reference) return ''
  const fresh = c.status === status ? 'candidate' : status
  void setMark(id, key, { status: fresh })
  return `${c.label}: ${MARK_NAME[fresh] || t('No mark')}`
}
export const MARK_NAME = { candidate: '', finalist: t('Finalist'), eliminated: t('Eliminated') } as const

/** Generates whatever the current step is. false: did not start, and the reason was shown. */
export async function generateGrid(id: string, body: GenerateGrid = {}): Promise<boolean> {
  // A change made a moment ago belongs to this generation.
  await written(id.replace(/^e:/, ''))
  const s = await attempt(() => id.startsWith('e:')
    ? api('POST /epoch/{project}/generate', { path: { project: id.slice(2) }, body })
    : api('POST /grids/{grid_id}/generate', { path: { grid_id: id }, body }))
  if (!s?.job) return false
  const { running } = useJobs.getState().queue
  if (running && running.id !== s.job.id && !store.getState().focus) notify(t('{job} is queued and starts after {current}', { job: s.job.title, current: running.title }))
  await readGrid(id)
  if (!id.startsWith('e:')) void readGridList()
  return true
}

// --- Events ---

const REFRESH_MS = 120
const pending = new Map<string, ReturnType<typeof setTimeout>>()
/** Several events in a row read the grid once. */
export function readSoon(id: string): void {
  if (pending.has(id)) return
  pending.set(id, setTimeout(() => { pending.delete(id); if (findGrid(store.getState(), id)) void readGrid(id) }, REFRESH_MS))
}

/** open: the grid on screen */
export function labEvent(o: { [K in keyof Events]: { kind: K; data: Events[K] } }[keyof Events], open: string | undefined): void {
  switch (o.kind) {
    case 'grid': readSoon(o.data.id); break
    case 'epoch': readSoon(projectGrid(o.data.id)); break
    case 'job': if (o.data.grid) readSoon(o.data.grid); break
    case 'test_prompts': void readTestPrompts(); if (open) readSoon(open); break
    case 'characters': case 'templates': case 'settings': case 'favorite': case 'release': if (open) readSoon(open)
  }
}
