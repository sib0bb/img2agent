import { create } from 'zustand'
import { shell, type ThemePreference } from '../api/shell'
import { makePersistent } from './persistent'

export type Field = 'studio' | 'characters' | 'lab' | 'gallery' | 'settings'
export type SettingSection = 'comfy' | 'folders' | 'generation' | 'templates' | 'backup' | 'llm' | 'view'

interface Ui {
  field: Field
  sidebarWide: boolean
  /** Each area remembers its own inspector */
  inspector: Partial<Record<Field, boolean>>
  settingSection: SettingSection
  theme: ThemePreference
  palette: boolean
  queueOpen: boolean
  /** The viewer is open: window buttons match the dark background, and the page behind ignores the keyboard */
  viewer: boolean
}

export const useUi = create<Ui>()(() => ({
  field: 'studio', sidebarWide: true, inspector: { studio: false, characters: true, gallery: true }, settingSection: 'comfy', theme: shell.theme,
  palette: false, queueOpen: false, viewer: false,
}))
makePersistent('ui', useUi, ({ field, sidebarWide, inspector, settingSection }) => ({ field, sidebarWide, inspector, settingSection }))

const darkSystem = matchMedia('(prefers-color-scheme: dark)')

function applyTheme(): void {
  const { theme, viewer } = useUi.getState()
  const dark = theme === 'system' ? darkSystem.matches : theme === 'dark'
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  if (viewer) shell.titleColor('#0f0f10', '#f5f5f7')
  else shell.titleColor(dark ? '#1c1c1e' : '#ffffff', dark ? '#f5f5f7' : '#1d1d1f')
}
applyTheme()
darkSystem.addEventListener('change', applyTheme)
useUi.subscribe((s, before) => {
  if (s.theme !== before.theme) shell.chooseTheme(s.theme)
  if (s.theme !== before.theme || s.viewer !== before.viewer) applyTheme()
})

export const goToArea = (field: Field) => useUi.setState({ field })
export const goToSetting = (settingSection: SettingSection) => useUi.setState({ field: 'settings', settingSection })
export const openInspector = (field: Field, open?: boolean) =>
  useUi.setState((s) => ({ inspector: { ...s.inspector, [field]: open ?? !s.inspector[field] } }))
export const changeTheme = () =>
  useUi.setState({ theme: document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark' })
