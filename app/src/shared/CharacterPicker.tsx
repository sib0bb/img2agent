// One character picker for Studio, extra characters, templates and Lab columns.
import { useMemo, useState, type KeyboardEvent } from 'react'
import { Check, ChevronDown, Plus, Search, Split, Star, Trash2 } from 'lucide-react'
import type { Character, Variant } from '../api/types'
import { activeVariant, findCharacter, changeCharacter, splitVariants, deleteVariants, selectVariant, fullTitle, useCharacters, newVariant } from '../state/characters'
import { attempt } from '../state/notification'
import { cx } from './format'
import { Button, Segmented } from './Controls'
import { usePendingEnter } from './hooks'
import { searchCharacter } from './characterSearch'
import { Popover, openMenu, type Anchor, type MenuItem } from './Layer'
import { VirtualList } from './VirtualList'
import { t } from '../i18n'

/** Variants are chosen with this menu everywhere. manage: also shows add, split and delete. */
export function VariantMenu({ character: k, manage, onSelect }: { character: Character; manage?: boolean; onSelect?: (variantId: string) => void }) {
  const currentVariant = useCharacters((s) => s.currentVariant)
  const now = activeVariant(k, currentVariant)
  if (k.variants.length === 1 && !manage) return <span className="variant single">{now.name}</span>
  const items = (): MenuItem[] => [
    ...k.variants.map((s): MenuItem => ({ name: s.name, icon: s.id === now.id ? Check : undefined, shortcut: s.id === k.default && k.variants.length > 1 ? t('default') : undefined, run: () => { selectVariant(k.id, s.id); onSelect?.(s.id) } })),
    ...(manage ? ['-', { name: t('New variant'), icon: Plus, shortcut: 'Ctrl D', run: () => void newVariant(now) }] satisfies MenuItem[] : []),
    ...(manage && k.variants.length > 1 ? [
      ...(now.id !== k.default ? [{ name: t('Make {variant} the default', { variant: now.name }), run: () => void attempt(() => changeCharacter(k.id, { default: now.id })) }] : []),
      { name: t('Make {variant} a separate character', { variant: now.name }), icon: Split, run: () => void splitVariants([now]) },
      { name: t('Delete variant {variant}', { variant: now.name }), icon: Trash2, danger: true, run: () => void deleteVariants([now], fullTitle(k, now)) },
    ] satisfies MenuItem[] : []),
  ]
  return (
    <button type="button" className="variant" data-hint={t('Variant')} aria-label={t('Variant: {name}', { name: now.name })} onClick={(e) => openMenu(e, items())}>
      <span>{now.name}</span><ChevronDown size={12} strokeWidth={2.2} />
    </button>
  )
}

type Tab = 'all' | 'favorite' | 'last'

export function CharacterPicker({ anchor, onClose, onSelect, selected, multi, except }: {
  anchor: Anchor; onClose: () => void; onSelect: (character: Character, variant: Variant) => void
  /** Selected variants */
  selected: string[]
  /** Stays open; each variant is selected on its own */
  multi?: boolean
  except?: string
}) {
  const list = useCharacters((s) => s.list)
  const lasts = useCharacters((s) => s.lasts)
  const currentVariant = useCharacters((s) => s.currentVariant)
  const [query, setQuery] = useState('')
  const [tab, setTab] = useState<Tab>('all')
  const [cursor, setCursor] = useState(0)
  const visible = useMemo(() => {
    const all = (list ?? []).filter((k) => k.id !== except)
    if (query.trim()) return searchCharacter(all, query)
    if (tab === 'favorite') return all.filter((k) => k.favorite)
    if (tab === 'last') return lasts.flatMap((id) => findCharacter(all, id) ?? [])
    return [...all].sort((a, b) => Number(b.favorite) - Number(a.favorite))
  }, [list, except, query, tab, lasts])
  const sizes = useMemo(() => visible.map(() => 34), [visible])

  function select(k: Character | undefined, s?: Variant) {
    if (!k) return
    onSelect(k, s ?? activeVariant(k, currentVariant))
    if (!multi) onClose()
  }
  const [enter, cancelEnter] = usePendingEnter(!!list, () => select(visible[cursor]))
  function onKey(e: KeyboardEvent) {
    const direction = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10 }[e.key]
    if (direction) { e.preventDefault(); setCursor((i) => Math.max(0, Math.min(visible.length - 1, i + direction))) }
    if (e.key === 'Enter' && !e.ctrlKey) { e.preventDefault(); enter() }
  }
  return (
    <Popover anchor={anchor} onClose={onClose} width={440} className="picker" name={t('Choose a character')}>
      <div className="picker-top">
        <label className="search"><Search size={15} /><input data-first-focus="" value={query} placeholder={t('Character or series')} onKeyDown={onKey} onChange={(e) => { setQuery(e.target.value); setCursor(0); cancelEnter() }} /></label>
        <Segmented label={t('List')} value={tab} onChange={(v) => { setTab(v); setQuery(''); setCursor(0) }}
          options={[{ value: 'all', name: t('All') }, { value: 'favorite', name: t('Favorites') }, { value: 'last', name: t('Recent') }]} />
      </div>
      <VirtualList className="picker-list" sizes={sizes} show={cursor} draw={(i, top) => {
        const k = visible[i]
        return (
          <div key={k.id} className={cx('ss', i === cursor && 'cursor')} style={{ top: top }} onMouseMove={() => i !== cursor && setCursor(i)}>
            <button type="button" tabIndex={-1} className="ss-name" aria-label={k.name} onClick={() => select(k)}>
              <span className="ss-approval">{k.variants.some((s) => selected.includes(s.id)) && <Check size={14} strokeWidth={2.5} />}</span><b>{k.name}</b><small>{k.series}</small>
            </button>
            {k.favorite && <Star size={12} className="gold" fill="currentColor" />}
            {multi && k.variants.length > 1
              ? <span className="ss-variants">{k.variants.map((s) => <button type="button" tabIndex={-1} key={s.id} className={cx('variant', selected.includes(s.id) && 'selected')} onClick={() => select(k, s)}>{s.name}</button>)}</span>
              : <VariantMenu character={k} onSelect={(id) => { if (!multi) select(k, k.variants.find((s) => s.id === id)) }} />}
          </div>
        )
      }} />
      {!visible.length && <p className="empty">{query ? t('No character found for “{query}”', { query }) : t('The list is empty')}</p>}
      {multi && <footer className="popover-footer"><span>{t('{n} selected', { n: selected.length })}</span><Button kind="main" onClick={onClose}>{t('Done')}</Button></footer>}
    </Popover>
  )
}
