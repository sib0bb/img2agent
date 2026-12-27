import { contextBridge, ipcRenderer } from 'electron'
import type { Shell, ThemePreference } from './shell-types'
import type { Language } from '../src/i18n'

const { theme, language, version } = ipcRenderer.sendSync('first') as { theme: ThemePreference; language: Language; version: string }

function listen<T>(channel: string) {
  return (f: (data: T) => void) => { ipcRenderer.on(channel, (_e, data: T) => f(data)) }
}

const shell: Shell = {
  theme,
  language,
  version,
  ready: () => ipcRenderer.send('ready'),
  chooseTheme: (t) => ipcRenderer.send('theme', t),
  chooseLanguage: (l) => ipcRenderer.send('language', l),
  titleColor: (background, text) => ipcRenderer.send('title', background, text),
  fullScreen: (open) => ipcRenderer.send('fullscreen', open),
  fullScreenChanged: listen('fullscreen'),
  watch: (open) => ipcRenderer.send('watch', open),
  covered: (yes) => ipcRenderer.send('covered', yes),
  save: () => ipcRenderer.send('save'),
  openOutside: (address) => ipcRenderer.send('outside', address),
  chooseFolder: (title, current) => ipcRenderer.invoke('folder-select', title, current),
  chooseData: () => ipcRenderer.invoke('data-select'),
  chooseProgram: (current) => ipcRenderer.invoke('program-select', current),
  engineStatus: (f) => { listen<Parameters<typeof f>[0]>('engine')(f); ipcRenderer.send('engine-ask') },
  tryEngine: () => ipcRenderer.send('engine-attempt'),
  showLog: () => ipcRenderer.send('log'),
  event: listen('event'),
  preview: listen('preview'),
  stop: (f) => listen<void>('stop')(f),
  flush: (f) => listen<void>('flush')(() => { void f().finally(() => ipcRenderer.send('flushed')) }),
  closing: (f) => listen<void>('closing')(f),
}

contextBridge.exposeInMainWorld('shell', shell)
