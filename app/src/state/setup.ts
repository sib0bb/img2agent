// Setup check (GET /setup) and the first-run checklist. Read only while one of them is on screen.
import { useEffect } from 'react'
import { create } from 'zustand'
import { api } from '../api/client'
import { shell } from '../api/shell'
import type { Setup, SetupItem } from '../api/types'
import { useCharacters } from './characters'
import { listenEvent } from './connect'
import { startComfy, useEngine, writeSetting } from './engine'
import { attempt } from './notification'
import { makePersistent } from './persistent'
import { goToSetting } from './ui'
import { t } from '../i18n'

interface SetupStore {
  setup?: Setup
  reading: boolean
  /** ComfyUI answered at least once in this app */
  connected: boolean
  /** The checklist was shown before there was a character: it stays until everything is done */
  started: boolean
  /** Hidden by the user, or every step is done */
  over: boolean
}
export const useSetup = create<SetupStore>()(() => ({ reading: false, connected: false, started: false, over: false }))
makePersistent('setup', useSetup, ({ connected, started, over }) => ({ connected, started, over }))

useEngine.subscribe((s) => { if (s.comfy.status === 'open' && !useSetup.getState().connected) useSetup.setState({ connected: true }) })

let again = false
export async function readSetup(): Promise<void> {
  if (useSetup.getState().reading) { again = true; return }
  useSetup.setState({ reading: true })
  do {
    again = false
    const setup = await attempt(() => api('GET /setup'))
    if (setup) useSetup.setState({ setup })
  } while (again)
  useSetup.setState({ reading: false })
}

/** Files can be copied outside the app: checked again when the window comes back. */
export function useSetupReading(on = true): void {
  const ready = useEngine((s) => s.engine.status === 'ready')
  useEffect(() => {
    if (!on || !ready) return
    const read = () => void readSetup()
    read()
    addEventListener('focus', read)
    const drop = listenEvent((o) => { if (o.kind === 'comfy' || o.kind === 'settings' || o.kind === 'templates') read() })
    return () => { removeEventListener('focus', read); drop() }
  }, [on, ready])
}

/** Whether Studio shows the checklist instead of an empty scene. */
export function useChecklist(): boolean {
  const count = useCharacters((s) => s.list?.length)
  const closed = useEngine((s) => s.comfy.status === 'closed')
  const { setup, connected, started, over } = useSetup()
  const show = count !== undefined && !over && (!count || started || (!connected && closed))
  useSetupReading(show)
  const done = !!count && !!setup?.connected && setup.models
  useEffect(() => {
    if (show && done) useSetup.setState({ over: true })
    else if (show && !count && !started) useSetup.setState({ started: true })
  }, [show, done, count, started])
  return show && !done
}

const FAMILIES = ['anima', 'sdxl']
/** Offered files that would complete a model family; empty if something still has to be downloaded. */
export function completing(items: SetupItem[]): string[] {
  const parts = FAMILIES.map((f) => items.filter((i) => i.id.startsWith(f)))
  const full = parts.find((p) => p.length && p.every((i) => i.state === 'ok' || i.action?.kind === 'use_model'))
  return full?.filter((i) => i.state !== 'ok').map((i) => i.id) ?? []
}

/** Model family to start with: Anima, unless only an SDXL checkpoint is available. */
export function readyFamily(): 'anima' | 'sdxl' {
  const items = useSetup.getState().setup?.items ?? []
  const ok = (family: string) => items.some((i) => i.id.startsWith(family)) && items.every((i) => !i.id.startsWith(family) || i.state === 'ok')
  const { anima = [], sdxl = [] } = useEngine.getState().options.models
  return (ok('sdxl') && !ok('anima')) || (!anima.length && sdxl.length > 0) ? 'sdxl' : 'anima'
}

export const useFoundModels = (ids: string[]) => attempt(async () => useSetup.setState({ setup: await api('POST /setup/use-models', { body: { ids } }) }))

/** Name and work of the button that fixes an item. */
export function setupFix(item: SetupItem): { name: string; run: () => void } | undefined {
  const { kind, value = '' } = item.action ?? {}
  switch (kind) {
    case 'start': return { name: t('Start ComfyUI'), run: () => void startComfy() }
    case 'choose_program': return { name: t('Choose program'), run: () => void chooseProgram() }
    case 'address': return { name: t('Find automatically'), run: () => void attempt(() => writeSetting({ comfy_address: '' })) }
    case 'folder': return value
      ? { name: t('Choose folder'), run: () => void shell.chooseFolder(item.title, '').then((folder) => { if (folder) void attempt(() => writeSetting({ [value]: folder })) }) }
      : { name: t('Folder settings'), run: () => goToSetting('folders') }
    case 'use_model': return { name: t('Use this file'), run: () => void useFoundModels([item.id]) }
    case 'link': return { name: t('Download page'), run: () => shell.openOutside(value) }
  }
}

export const chooseProgram = () => shell.chooseProgram(useEngine.getState().settings?.comfy_launcher ?? '')
  .then((program) => { if (program) void attempt(() => writeSetting({ comfy_launcher: program })) })
