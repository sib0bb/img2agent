// Sends engine events to the stores.
import { shell } from '../api/shell'
import type { EventMessage } from '../api/types'
import { useUi } from './ui'
import { notify } from './notification'
import { resetStep, stepEvent, frameArrived, requestPreview } from './progress'
import { stopRunning, refreshJobs, jobEvent, readQueue, itemEvent, favoriteEvent } from './jobs'
import { readCharacters } from './characters'
import { rescuer } from './recovery'
import { readSettings, comfyChanged, readStatus, readTrainings, readOptions, useEngine } from './engine'
import { allWritten } from '../lab/state'
import { sendFields, flushAll, rescueDrafts } from './drafts'
import { t } from '../i18n'

/** Event listeners: screens subscribe for their own data (grid, epoch, release…). */
const listeners = new Set<(o: EventMessage) => void>()
export function listenEvent(f: (o: EventMessage) => void): () => void {
  listeners.add(f)
  return () => { listeners.delete(f) }
}

const pendingCharacters = new Set<string>()
let characterTime: ReturnType<typeof setTimeout> | undefined
function charactersChanged(ids: string[]): void {
  if (ids.length) ids.forEach((i) => pendingCharacters.add(i))
  else pendingCharacters.add('*')
  clearTimeout(characterTime)
  characterTime = setTimeout(() => {
    const list = pendingCharacters.has('*') ? [] : [...pendingCharacters]
    pendingCharacters.clear()
    void readCharacters(list)
    void readStatus()
  }, 150)
}

function dispatch(o: EventMessage): void {
  switch (o.kind) {
    case 'comfy': {
      const before = useEngine.getState().comfy.status
      comfyChanged(o.data)
      if (o.data.status === 'open' && before !== 'open') { void readOptions(); charactersChanged([]) }
      break
    }
    case 'job': jobEvent(o.data); break
    case 'item':
      if (o.data.status === 'running') resetStep(o.data.job_id, o.data.no)
      itemEvent(o.data)
      break
    case 'progress': stepEvent(o.data); break
    case 'queue': void readQueue(); break
    case 'characters': charactersChanged(o.data.ids); break
    case 'outputs': charactersChanged([]); break
    case 'favorite': favoriteEvent(o.data); break
    case 'settings': void readSettings(); void readTrainings(); break
    case 'epoch': void readTrainings(); break
  }
  listeners.forEach((f) => f(o))
}

let rescued = false
async function readAll(): Promise<void> {
  lastRefresh = Date.now()
  const ready = Promise.all([readCharacters(), readSettings()])
  refreshJobs()
  void readStatus()
  void readOptions()
  void readTrainings()
  await ready
  // What could not be saved without the engine; on the first connection also leftovers of the last session.
  await sendFields()
  if (!rescued) { rescued = true; await rescueDrafts(rescuer) }
}

const REFRESH_INTERVAL_MS = 20_000
let lastRefresh = 0

/** Changes made outside the app (moved LoRA, new epoch) send no event: check when the window or screen comes back. */
function readOutside(): void {
  if (document.hidden || useEngine.getState().engine.status !== 'ready' || Date.now() - lastRefresh < REFRESH_INTERVAL_MS) return
  lastRefresh = Date.now()
  void readCharacters()
  void readOptions()
  void readTrainings()
}

export function connectEngine(): void {
  let previousConnection = 0
  shell.engineStatus((engine) => {
    useEngine.setState({ engine })
    if (engine.status !== 'ready' || engine.connection === previousConnection) return
    if (previousConnection) notify(t('Engine reconnected'))
    previousConnection = engine.connection
    void readAll()
  })
  shell.flush(async () => { await flushAll(useEngine.getState().engine.status === 'ready'); await allWritten() })
  shell.closing(() => useEngine.setState({ closing: true }))
  shell.event(dispatch)
  shell.preview(frameArrived)
  shell.stop(() => void stopRunning())
  document.addEventListener('visibilitychange', () => { shell.covered(document.hidden); readOutside() })
  addEventListener('focus', readOutside)
  useUi.subscribe((s, before) => { if (s.field !== before.field) readOutside() })
  const inStudio = () => requestPreview('studio', useUi.getState().field === 'studio')
  inStudio()
  useUi.subscribe(inStudio)
}
