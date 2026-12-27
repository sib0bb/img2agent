// The contract between the main process and the window.
import type { EventMessage } from '../src/api/types'
import type { Language } from '../src/i18n'

export type EngineStatus =
  | { status: 'starting' }
  /** The engine of the last session is finishing its backup; connects by itself afterwards */
  | { status: 'waiting' }
  | { status: 'ready'; connection: number }
  | { status: 'connection_lost'; message: string }
  | { status: 'error'; message: string; hint: string }

export interface PreviewFrame { job_id: string; no: number; kind: string; data: Uint8Array<ArrayBuffer> }

export type ThemePreference = 'dark' | 'light' | 'system'

export interface Shell {
  /** Needed before the first paint */
  theme: ThemePreference
  language: Language
  version: string
  ready(): void
  chooseTheme(theme: ThemePreference): void
  /** Saves unsaved text, stores the language and reloads the window */
  chooseLanguage(language: Language): void
  /** Colors of the window buttons: the viewer is dark in every theme */
  titleColor(background: string, text: string): void
  fullScreen(open: boolean): void
  fullScreenChanged(f: (open: boolean) => void): void
  /** Is anyone watching the live preview */
  watch(open: boolean): void
  /** The window is hidden or covered by others */
  covered(yes: boolean): void
  /** Writes stored text to disk at once */
  save(): void
  openOutside(address: string): void
  chooseFolder(title: string, current: string): Promise<string>
  /** Asks for the data folder; the app restarts if it changes */
  chooseData(): Promise<void>
  chooseProgram(current: string): Promise<string>
  engineStatus(f: (d: EngineStatus) => void): void
  tryEngine(): void
  showLog(): void
  event(f: (o: EventMessage) => void): void
  preview(f: (k: PreviewFrame) => void): void
  stop(f: () => void): void
  /** Just before quitting or reloading: saves the fields being edited. The main process goes on when the promise ends. */
  flush(f: () => Promise<void>): void
  /** The app is closing */
  closing(f: () => void): void
}
