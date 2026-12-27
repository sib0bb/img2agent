import { Bot, Database, FolderOpen, Image, LayoutTemplate, MonitorCog, Plug, type LucideIcon } from 'lucide-react'
import type { SettingSection } from '../state/ui'
import { t } from '../i18n'

export const SETTING_SECTIONS: { section: SettingSection; name: string; icon: LucideIcon }[] = [
  { section: 'comfy', name: 'ComfyUI', icon: Plug },
  { section: 'folders', name: t('Folders'), icon: FolderOpen },
  { section: 'generation', name: t('Generation'), icon: Image },
  { section: 'templates', name: t('Templates'), icon: LayoutTemplate },
  { section: 'backup', name: t('Backup'), icon: Database },
  { section: 'llm', name: t('AI agents'), icon: Bot },
  { section: 'view', name: t('Appearance'), icon: MonitorCog },
]

/** Single settings that the command palette can find */
export const SETTING_COMMANDS: [string, SettingSection][] = [
  [t('ComfyUI address'), 'comfy'], [t('Restart ComfyUI'), 'comfy'], [t('Check setup'), 'comfy'], [t('Output folder'), 'folders'], [t('LoRA folder'), 'folders'], [t('Training folder'), 'folders'],
  [t('Live preview'), 'generation'], [t('Notify when a job finishes'), 'generation'], [t('Time limit per image'), 'generation'], [t('Anima template'), 'templates'], [t('SDXL template'), 'templates'],
  [t('Restore a backup'), 'backup'], [t('Git repository'), 'backup'], [t('Recent changes'), 'backup'], [t('Agent approval limit'), 'llm'], [t('Agent access'), 'llm'], [t('Language'), 'view'], [t('Theme'), 'view'],
]
