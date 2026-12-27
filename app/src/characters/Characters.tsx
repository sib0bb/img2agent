import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { AlertTriangle, Check, ChevronDown, ChevronUp, FlaskConical, MoreHorizontal, Search, Star, Trash2, X } from 'lucide-react'
import type { Character } from '../api/types'
import { useUi } from '../state/ui'
import { listRows, computeSelection, seriesName, isFaulty, useCharacterScreen, jumpToTyped, type Sort } from '../state/characterScreen'
import { activeVariant, repairFiles, changeFavorite, useCharacters, newVariant } from '../state/characters'
import { addVariantsToTest } from '../state/lab'
import { generateWithCharacter } from '../state/studio'
import { language, t, tn } from '../i18n'
import { cx, daysAgo } from '../shared/format'
import { LinkButton, Button, Segmented } from '../shared/Controls'
import { layerOpen, openMenu } from '../shared/Layer'
import { VirtualList } from '../shared/VirtualList'
import { BrokenRecords } from './BrokenRecords'
import { Merge } from './Merge'
import { multiMenu, characterMenu, deleteSelected, selectedCharacters } from './operations'
import { CharacterInspector } from './CharacterInspector'
import { BulkEdit } from './BulkEdit'

const ROW = 34
const TITLE = 28
const HEADER = 34
const WRITE_INTERVAL_MS = 800
const COLUMNS: [Sort, string][] = [['name', t('Name')], ['variant', t('Variant')], ['image', t('Images')], ['last', t('Last used')]]
const put = useCharacterScreen.setState

function Tools({ visible, all }: { visible: number; all: Character[] }) {
  const { query, filter, series, family } = useCharacterScreen()
  const seriesList = useMemo(() => [...Map.groupBy(all, seriesName)].map(([name, ks]) => [name, ks.length] as const).sort((a, b) => a[0].localeCompare(b[0], language())), [all])
  const faulty = all.filter(isFaulty)
  const fixable = faulty.filter((k) => k.variants.some((s) => s.problems.some((x) => x.suggestion))).length
  return (
    <div className="list-tools">
      <label className="search"><Search size={15} /><input data-search="" value={query} placeholder={t('Search')} aria-label={t('Search characters')} onChange={(e) => put({ query: e.target.value })}
        onKeyDown={(e) => { if (e.key === 'ArrowDown' || e.key === 'Enter') { e.preventDefault(); document.querySelector<HTMLElement>('[data-character-list]')?.focus() } if (e.key === 'Escape') put({ query: '' }) }} />
        {query && <button type="button" aria-label={t('Clear search')} onClick={() => put({ query: '' })}><X size={13} /></button>}</label>
      <Segmented label={t('Filter')} value={filter} onChange={(v) => put({ filter: v })} options={[{ value: 'all', name: t('All') }, { value: 'favorite', name: t('Favorites') }, ...(faulty.length ? [{ value: 'faulty' as const, name: t('Missing files ({n})', { n: faulty.length }) }] : [])]} />
      <Button active={!!series} onClick={(e) => openMenu(e, [{ name: t('All series'), icon: series ? undefined : Check, run: () => put({ series: '' }) }, '-', ...seriesList.map(([name, n]) => ({ name, shortcut: String(n), icon: series === name ? Check : undefined, run: () => put({ series: name }) }))])}><span className="shorten">{series || t('All series')}</span><ChevronDown size={13} /></Button>
      {series && <Button icon={X} hint={t('Remove the series filter')} onClick={() => put({ series: '' })} />}
      {all.some((k) => k.variants.some((s) => s.family === 'sdxl')) && <Button active={!!family} onClick={(e) => openMenu(e, ([['', t('Anima and SDXL')], ['anima', 'Anima'], ['sdxl', 'SDXL']] as const).map(([value, name]) => ({ name, icon: family === value ? Check : undefined, run: () => put({ family: value }) })))}>{family === 'sdxl' ? 'SDXL' : family ? 'Anima' : t('Anima and SDXL')}<ChevronDown size={13} /></Button>}
      <span className="spacer" />
      {fixable > 0 && <span className="row-warning"><AlertTriangle size={14} />{tn(fixable, '{n} character has moved files', '{n} characters have moved files')}<LinkButton onClick={() => void repairFiles()}>{t('Fix')}</LinkButton></span>}
      <span className="dim">{tn(visible, '{n} character', '{n} characters')}</span>
    </div>
  )
}

function ColumnHeader() {
  const { sort, decreasing } = useCharacterScreen()
  /** Ascending, descending, then back to the list grouped by series. */
  const reorder = (s: Sort) => put(sort !== s ? { sort: s, decreasing: false } : decreasing || s === 'favorite' ? { sort: 'series', decreasing: false } : { decreasing: true })
  return (
    <div className="kl-header">
      <button type="button" tabIndex={-1} aria-label={t('Sort by favorite')} className={cx(sort === 'favorite' && 'active')} onClick={() => reorder('favorite')}><Star size={13} /></button>
      {COLUMNS.map(([s, name]) => <button key={s} type="button" tabIndex={-1} className={cx(sort === s && 'active')} onClick={() => reorder(s)}>{name}{sort === s && (decreasing ? <ChevronDown size={12} /> : <ChevronUp size={12} />)}</button>)}
    </div>
  )
}

function CharacterList({ list, onMerge }: { list: Character[]; onMerge: () => void }) {
  const screen = useCharacterScreen()
  const { query, filter, series, family, sort, decreasing, selected, cursor } = screen
  const box = useRef<HTMLDivElement>(null)
  const written = useRef({ text: '', moment: 0 })
  const rows = useMemo(() => listRows(list, { query, filter, series, family, sort, decreasing }), [list, query, filter, series, family, sort, decreasing])
  const sizes = useMemo(() => rows.map((s) => s.kind === 'title' ? TITLE : ROW), [rows])
  const order = useMemo(() => rows.flatMap((s) => s.kind === 'character' ? s.k : []), [rows])
  const ids = useMemo(() => order.map((k) => k.id), [order])
  const i = ids.indexOf(cursor)
  const grouped = sort === 'series'

  useEffect(() => { if (document.activeElement === document.body) box.current?.focus({ preventScroll: true }) }, [])

  const goTo = (fresh: number, range = false) => {
    const target = ids[Math.max(0, Math.min(ids.length - 1, fresh))]
    if (target) put({ selected: computeSelection(ids, selected, target, { range }), cursor: target })
  }
  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.target !== e.currentTarget) return
    const k = order[i]
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 12, PageUp: -12, Home: -1e6, End: 1e6 }[e.key]
    if (step) goTo(i < 0 ? 0 : i + step, e.shiftKey)
    else if (e.key === 'Enter' && !e.ctrlKey && k) generateWithCharacter(k.id)
    else if (e.key === 'Delete' && selected.length) void deleteSelected()
    else if (e.key === 'Escape' && selected.length > 1) put({ selected: cursor ? [cursor] : [] })
    else if (e.ctrlKey && e.key.toLowerCase() === 'a') put({ selected: ids })
    else if (e.ctrlKey && e.key.toLowerCase() === 'd' && k) void newVariant(activeVariant(k, useCharacters.getState().currentVariant))
    else if (e.key.length === 1 && !e.ctrlKey && !e.altKey) {
      const y = written.current
      y.text = e.timeStamp - y.moment < WRITE_INTERVAL_MS ? y.text + e.key : e.key
      y.moment = e.timeStamp
      const found = jumpToTyped(order, y.text)
      if (found) goTo(ids.indexOf(found.id))
    } else return
    e.preventDefault()
  }
  function press(e: MouseEvent, id: string) {
    if (e.button || (e.target as Element).closest('button')) return
    e.preventDefault()
    box.current!.focus({ preventScroll: true })
    put({ selected: computeSelection(ids, selected, id, { range: e.shiftKey, toggle: e.ctrlKey }), cursor: id })
  }
  function menu(e: MouseEvent, k: Character) {
    if (!selected.includes(k.id)) put({ selected: [k.id], cursor: k.id })
    openMenu(e, selected.length > 1 && selected.includes(k.id) ? multiMenu(onMerge) : characterMenu(k))
  }
  const seriesTitle = (name: string, count: number, top?: number) => <h3 key={`b-${name}`} className="kl-series" style={{ top: top }}><span className="shorten" title={name}>{name}</span><small>{count}</small></h3>
  return (
    <VirtualList className="character-list" boxRef={box} sizes={sizes} titleSize={HEADER} top={HEADER + (grouped ? TITLE : 0)} show={rows.findIndex((s) => s.kind === 'character' && s.k.id === cursor)}
      onKeyDown={onKey} onFocus={() => { if (i < 0) goTo(0) }} role="listbox" tabIndex={0} aria-multiselectable aria-label={t('Characters')} aria-activedescendant={i >= 0 ? `k-${cursor}` : undefined}
      {...{ 'data-character-list': '' }}
      title={(scroll, offset) => {
        // Sticky series title: the series of the topmost row.
        let b = grouped ? rows.findIndex((_, n) => offset[n + 1] > scroll) : -1
        while (b > 0 && rows[b].kind !== 'title') b--
        const s = rows[b]
        return <div className="kl-top"><ColumnHeader />{s?.kind === 'title' && scroll > 0 && seriesTitle(s.series, s.count)}</div>
      }}
      draw={(n, top) => {
        const s = rows[n]
        if (s.kind === 'title') return seriesTitle(s.series, s.count, top)
        const { k } = s
        return (
          <div key={k.id} id={`k-${k.id}`} role="option" aria-selected={selected.includes(k.id)} className={cx('kl-row', selected.includes(k.id) && 'selected', k.id === cursor && 'cursor')} style={{ top: top }}
            onMouseDown={(e) => press(e, k.id)} onDoubleClick={(e) => { if (!(e.target as Element).closest('button')) generateWithCharacter(k.id) }} onContextMenu={(e) => menu(e, k)}>
            <button type="button" tabIndex={-1} className={cx('kl-favorite', k.favorite && 'solid')} aria-label={k.favorite ? t('Remove from favorites') : t('Add to favorites')} onClick={() => void changeFavorite(k)}><Star size={14} strokeWidth={1.75} fill={k.favorite ? 'currentColor' : 'none'} /></button>
            <span className="kl-name"><b title={k.name}>{k.name}</b>{!grouped && <small>{k.series}</small>}{isFaulty(k) && <i data-hint={t('A LoRA or model file is missing')}><AlertTriangle size={13} /></i>}</span>
            <span className="kl-variants">{k.variants.map((x) => x.name).join(', ')}</span><span className="kl-number">{k.image_count}</span><span className="kl-number">{daysAgo(k.last_generation)}</span>
          </div>
        )
      }} />
  )
}

export function Characters() {
  const list = useCharacters((s) => s.list)
  const inspector = useUi((s) => !!s.inspector.characters)
  const screen = useCharacterScreen()
  const [merge, setMerge] = useState(false)
  const count = useMemo(() => listRows(list ?? [], screen).filter((s) => s.kind === 'character').length, [list, screen])
  const selected = useMemo(() => screen.selected.flatMap((id) => list?.find((k) => k.id === id) ?? []), [screen.selected, list])
  // Deleted or merged characters leave the selection; with nothing selected, the first one is, so the inspector is not empty.
  useEffect(() => {
    if (!list?.length || selected.length) return
    const first = listRows(list, useCharacterScreen.getState()).find((s) => s.kind === 'character')
    if (first?.kind === 'character') put({ selected: [first.k.id], cursor: first.k.id })
  }, [list, selected.length])
  useEffect(() => {
    // Delete and New variant also work when the list is not focused, for example after a click in the inspector.
    const press = (e: globalThis.KeyboardEvent) => {
      if (e.defaultPrevented || layerOpen() || /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement).tagName)) return
      const ks = selectedCharacters()
      if (e.key === 'Delete' && ks.length) { e.preventDefault(); void deleteSelected() }
      if (e.ctrlKey && e.key.toLowerCase() === 'd' && ks.length === 1) { e.preventDefault(); void newVariant(activeVariant(ks[0], useCharacters.getState().currentVariant)) }
    }
    addEventListener('keydown', press)
    return () => removeEventListener('keydown', press)
  }, [])
  const clear = () => put({ query: '', filter: 'all', series: '', family: '' })
  return (
    <div className="body">
      <div className="content characters">
        <Tools visible={count} all={list ?? []} />
        <BrokenRecords />
        <CharacterList list={list ?? []} onMerge={() => setMerge(true)} />
        {list && !count && <div className="empty list-empty">{list.length ? <><p>{t('No characters match this filter')}</p><Button onClick={clear}>{t('Clear filter')}</Button></> : <p>{t('No characters yet. Use New character to add one from a PNG or a LoRA.')}</p>}</div>}
        {selected.length > 1 && (
          <div className="selection-bar">
            <b>{t('{n} selected', { n: selected.length })}</b>
            <Button icon={FlaskConical} onClick={() => addVariantsToTest(selected.map((k) => activeVariant(k, useCharacters.getState().currentVariant).id))}>{t('Add to test')}</Button>
            <Button icon={Trash2} onClick={() => void deleteSelected()}>{t('Delete')}</Button><Button icon={MoreHorizontal} hint={t('More')} onClick={(e) => openMenu(e, multiMenu(() => setMerge(true)))} />
            <Button icon={X} hint={t('Clear selection')} shortcut="Esc" onClick={() => put({ selected: screen.cursor ? [screen.cursor] : [] })} />
          </div>
        )}
      </div>
      {inspector && (
        <aside className="inspector">
          {selected.length > 1 ? <div className="inspector-inner"><div className="inspector-body"><h2 className="large-name">{tn(selected.length, '{n} character', '{n} characters')}</h2><BulkEdit characters={selected} onMerge={() => setMerge(true)} /></div></div>
            : selected[0] ? <CharacterInspector key={selected[0].id} character={selected[0]} /> : <p className="empty">{list && t('Select a character')}</p>}
        </aside>
      )}
      {merge && selected.length > 1 && <Merge characters={selected} onClose={() => setMerge(false)} />}
    </div>
  )
}
