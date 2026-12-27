import { useEffect, useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'
import { ChevronDown, FlaskConical, Search } from 'lucide-react'
import { api } from '../api/client'
import type { LoraList } from '../api/types'
import { attempt } from '../state/notification'
import { useEngine } from '../state/engine'
import { cx, fileName, matches } from './format'
import { Button, Segmented } from './Controls'
import { usePendingEnter } from './hooks'
import { Popover, openMenu, type Anchor } from './Layer'
import { VirtualList } from './VirtualList'
import { t } from '../i18n'

type Family = 'anima' | 'sdxl'

/** LoRA file picker. With a family only its files are listed; files of unknown family always show. */
export function LoraPicker({ anchor, onClose, onSelect, family, except = [], footer, toTest }: {
  anchor: Anchor; onClose: () => void; onSelect: (name: string, family: Family) => void
  /** Not asked when fixed */
  family?: Family
  except?: string[]; footer?: ReactNode
  /** Starts in the "LoRAs to try" folder (Lab); lists all if that folder is empty */
  toTest?: boolean
}) {
  const [data, setData] = useState<LoraList>()
  const [query, setQuery] = useState('')
  const [selectedFamily, setSelectedFamily] = useState<Family>(family ?? 'anima')
  const trial = (useEngine((s) => s.settings?.trial_folder) ?? '').replace(/\//g, '\\').replace(/^\\+|\\+$/g, '')
  const [selectedFolder, setFolder] = useState<string>()
  const [cursor, setCursor] = useState(0)
  useEffect(() => { void attempt(() => api('GET /loras')).then((v) => setData(v ?? { loras: [], folders: [], comfy_open: false })) }, [])
  const inside = (name: string, k: string) => name.toLowerCase().startsWith(k.toLowerCase() + '\\')
  const hasTrial = useMemo(() => !!trial && !!data?.loras.some((l) => inside(l.name, trial) && (l.family === selectedFamily || !l.family) && !except.includes(l.name)), [data, trial, selectedFamily, except])
  const folder = selectedFolder ?? (toTest && hasTrial ? trial : '')
  const visible = useMemo(() => (data?.loras ?? []).filter((l) =>
    (l.family === selectedFamily || !l.family) && !except.includes(l.name) && (!folder || inside(l.name, folder)) && (!query.trim() || matches(query, l.name))),
  [data, selectedFamily, folder, query, except])
  const sizes = useMemo(() => visible.map(() => 42), [visible])
  const select = (i: number) => { const l = visible[i]; if (l) { onSelect(l.name, selectedFamily); onClose() } }
  const [enter, cancelEnter] = usePendingEnter(!!data, () => select(cursor))
  function onKey(e: KeyboardEvent) {
    const direction = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key]
    if (direction) { e.preventDefault(); setCursor((i) => Math.max(0, Math.min(visible.length - 1, i + direction))) }
    if (e.key === 'Enter') { e.preventDefault(); enter() }
  }
  const folders = (data?.folders ?? []).map(([k]) => k)
  return (
    <Popover anchor={anchor} onClose={onClose} width={420} className="picker" name={t('Choose a LoRA')}>
      <div className="picker-top">
        <label className="search"><Search size={15} /><input data-first-focus="" placeholder={t('Search LoRAs')} value={query} onKeyDown={onKey} onChange={(e) => { setQuery(e.target.value); setCursor(0); cancelEnter() }} /></label>
        {!family && <Segmented label={t('Family')} value={selectedFamily} onChange={(v) => { setSelectedFamily(v); setCursor(0) }} options={[{ value: 'anima', name: 'Anima' }, { value: 'sdxl', name: 'SDXL' }]} />}
        <Button active={!!folder} onClick={(e) => openMenu(e, [{ name: t('All folders'), run: () => setFolder('') }, ...(trial ? [{ name: t('LoRAs to try'), icon: FlaskConical, run: () => { setFolder(trial); setCursor(0) } }] : []), '-', ...folders.map((k) => ({ name: k.replace(/\\/g, ' › '), run: () => { setFolder(k); setCursor(0) } }))])}>
          <span className="shorten">{!folder ? t('Folder') : folder === trial ? t('To try') : folder.split('\\').at(-1)}</span><ChevronDown size={13} />
        </Button>
      </div>
      <VirtualList className="picker-list" sizes={sizes} show={cursor} draw={(i, top) => {
        const { name, folder: place } = fileName(visible[i].name)
        return (
          <button key={visible[i].name} type="button" tabIndex={-1} className={cx('ls', i === cursor && 'cursor')} style={{ top: top }} title={visible[i].name} onClick={() => select(i)} onMouseMove={() => i !== cursor && setCursor(i)}>
            <span><b>{name}</b><small>{place}</small></span>{visible[i].used_by.length > 0 && <small>{t('used by {n}', { n: visible[i].used_by.length })}</small>}
          </button>
        )
      }} />
      {!visible.length && <p className="empty">{!data ? t('Reading the LoRA list') : query ? t('No LoRA found for “{query}”', { query }) : t('No LoRAs found')}</p>}
      {footer && <footer className="popover-footer">{footer}</footer>}
    </Popover>
  )
}
