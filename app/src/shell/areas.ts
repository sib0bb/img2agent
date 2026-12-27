// Sidebar areas. The shortcuts (Ctrl 1…) follow this order.
import { FlaskConical, Image, LayoutGrid, List, Settings2, type LucideIcon } from 'lucide-react'
import type { Field } from '../state/ui'
import { t } from '../i18n'

export const FIELDS: { field: Field; name: string; icon: LucideIcon; inspector?: boolean }[] = [
  { field: 'studio', name: t('Studio'), icon: Image, inspector: true },
  { field: 'characters', name: t('Characters'), icon: List, inspector: true },
  { field: 'lab', name: t('Lab'), icon: FlaskConical },
  { field: 'gallery', name: t('Gallery'), icon: LayoutGrid, inspector: true },
  { field: 'settings', name: t('Settings'), icon: Settings2 },
]
