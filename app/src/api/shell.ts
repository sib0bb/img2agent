import type { Shell } from '../../electron/shell-types'
import { language, setLanguage } from '../i18n'

declare global { interface Window { shell: Shell } }

export const shell: Shell = window.shell
// Runs before any module that translates its constants; main.tsx imports this file first.
setLanguage(shell.language)
document.documentElement.lang = language()
export type { EngineStatus, PreviewFrame, ThemePreference } from '../../electron/shell-types'
