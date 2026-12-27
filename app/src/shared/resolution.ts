import { t } from '../i18n'
export interface PresetSize { name: string; w: number; h: number }
export const PRESET_SIZES: PresetSize[] = [{ name: t('Portrait'), w: 832, h: 1216 }, { name: t('Landscape'), w: 1216, h: 832 }, { name: t('Square'), w: 1024, h: 1024 }, { name: t('Tall'), w: 1024, h: 1536 }]
