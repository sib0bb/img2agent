import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowUp, Check, ChevronDown, Search, X } from 'lucide-react'
import { goToSetting, useUi } from '../state/ui'
import { listenEvent } from '../state/connect'
import {
  EMPTY_FILTER, hasMore, selectFromGallery, galleryEvent, refreshGallery, scanFolder, applyFilter, hasFilter, useGallery, type Kind,
} from '../state/gallery'
import { findCharacter, useCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { language, t, tn } from '../i18n'
import { imageMenu, ImageActions, changeFavorite } from '../image/Actions'
import { ImageDetails } from '../image/ImageDetails'
import { Viewer, type Location } from '../image/Viewer'
import { ThumbGrid, type TilesRow } from '../image/ThumbGrid'
import { isFavorite, type ImageItem } from '../image/item'
import { isWriting } from '../shell/shortcuts'
import { sizeText } from '../shared/format'
import { LinkButton, Button, Slider, Segmented } from '../shared/Controls'
import { useDelayed } from '../shared/hooks'
import { CharacterPicker } from '../shared/CharacterPicker'
import { takeAnchor, layerOpen, openMenu, type Anchor } from '../shared/Layer'
import { verticalNeighbor, fileTitle, PRESET_DATES, folder, dateName } from './calc'

const KINDS: [Kind, string][] = [['all', t('All images')], ['upscale', t('Upscaled only')], ['without_upscale', t('Without upscaled')], ['no_save', t('Without a saved character')]]
const folderName = (k: string) => k === '' ? t('All folders') : k === '.' ? t('Main folder') : k.replaceAll('/', ' › ')
const WRITE_MS = 250
const EVENT_MS = 400
/** Scrolled further than this, new images do not move the list. */
const PEAK = 120
const LAST_LEFT = 30

function SearchField() {
  const search = useGallery((s) => s.filter.search)
  const [text, setText] = useState(search)
  const last = useDelayed(text, WRITE_MS)
  useEffect(() => { if (last !== useGallery.getState().filter.search) applyFilter({ search: last }) }, [last])
  useEffect(() => setText(search), [search])
  const clear = () => { setText(''); applyFilter({ search: '' }) }
  return (
    <label className="search" data-hint={t('Searches prompts and file names. Separate several with commas: red dress, rain')} data-shortcut="Ctrl F">
      <Search size={15} />
      <input data-search="" value={text} placeholder={t('Search prompts')} aria-label={t('Search prompts')} spellCheck={false} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Escape') clear(); if (e.key === 'Enter') applyFilter({ search: text }) }} />
      {text && <button type="button" aria-label={t('Clear search')} onClick={clear}><X size={13} /></button>}
    </label>
  )
}

function Tools() {
  const { filter, options, total, size } = useGallery()
  const character = useCharacters((s) => findCharacter(s.list, filter.character))
  const [anchor, setAnchor] = useState<Anchor>()
  const variant = character?.variants.find((s) => s.id === filter.variant)
  const mark = (active: boolean) => active ? Check : undefined
  return (
    <div className="list-tools">
      <SearchField />
      <Segmented label={t('Filter')} value={filter.favorite ? 'favorite' : 'all'} onChange={(v) => applyFilter({ favorite: v === 'favorite' })} options={[{ value: 'all', name: t('All') }, { value: 'favorite', name: t('Favorites') }]} />
      <Button active={!!filter.character} disabled={filter.kind === 'no_save'} onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}><span className="shorten">{filter.character ? character?.name ?? t('Deleted character') : t('Character')}</span><ChevronDown size={13} /></Button>
      {character && character.variants.length > 1 && (
        <Button active={!!variant} onClick={(e) => openMenu(e, [{ name: t('All variants'), icon: mark(!variant), run: () => applyFilter({ variant: '' }) }, '-',
          ...character.variants.map((s) => ({ name: s.name, icon: mark(s === variant), shortcut: String(s.image_count), run: () => applyFilter({ variant: s.id }) }))])}><span className="shorten">{variant?.name ?? t('Variant')}</span><ChevronDown size={13} /></Button>
      )}
      {filter.character && <Button icon={X} hint={t('Remove the character filter')} onClick={() => applyFilter({ character: '', variant: '' })} />}
      <Button active={!!filter.folder} onClick={(e) => openMenu(e, [{ name: folderName(''), icon: mark(!filter.folder), run: () => applyFilter({ folder: '' }) }, '-',
        ...(options?.folders ?? []).map((k) => ({ name: folderName(k.name), icon: mark(k.name === filter.folder), shortcut: String(k.count), run: () => applyFilter({ folder: k.name }) }))])}><span className="shorten">{filter.folder ? folderName(filter.folder) : t('Folder')}</span><ChevronDown size={13} /></Button>
      <Button active={!!filter.date} onClick={(e) => openMenu(e, [...PRESET_DATES.map(([d, name]) => ({ name, icon: mark(d === filter.date), run: () => applyFilter({ date: d }) })), '-',
        ...(options?.months ?? []).map((a) => ({ name: dateName(a.name), icon: mark(a.name === filter.date), shortcut: String(a.count), run: () => applyFilter({ date: a.name }) }))])}>{filter.date ? dateName(filter.date) : t('Date')}<ChevronDown size={13} /></Button>
      <Button active={filter.kind !== 'all'} onClick={(e) => openMenu(e, KINDS.map(([d, name]) => ({ name, icon: mark(d === filter.kind), run: () => applyFilter({ kind: d }) })))}>{filter.kind === 'all' ? t('Type') : KINDS.find(([d]) => d === filter.kind)![1]}<ChevronDown size={13} /></Button>
      {hasFilter(filter) && <LinkButton onClick={() => applyFilter(EMPTY_FILTER)}>{t('Clear')}</LinkButton>}
      <span className="spacer" />
      <span className="dim" role="status">{total !== undefined && tn(total, '{n} image', '{n} images', { n: total.toLocaleString(language()) })}</span>
      <span className="gallery-size"><Slider label={t('Thumbnail size')} min={110} max={420} step={10} value={size} onChange={(v) => useGallery.setState({ size: v })} reset={() => useGallery.setState({ size: 220 })} /></span>
      {anchor && <CharacterPicker anchor={anchor} selected={character?.variants.map((s) => s.id) ?? []} onSelect={(k) => applyFilter({ character: k.id, variant: '' })} onClose={() => setAnchor(undefined)} />}
    </div>
  )
}

function EmptyGallery() {
  const { error, total, filter, options } = useGallery()
  if (error) return <div className="empty full-size"><p>{error.text}</p>{error.hint && <small>{error.hint}</small>}<Button onClick={() => goToSetting('folders')}>{t('Open folder settings')}</Button></div>
  if (total === undefined) return null
  if (hasFilter(filter)) return <div className="empty full-size"><p>{t('No images match')}</p>{!!options?.unread && !!filter.search && <small>{t('Some image prompts have not been read yet')}</small>}<Button onClick={() => applyFilter(EMPTY_FILTER)}>{t('Clear filters')}</Button></div>
  return <p className="empty full-size">{options?.scanning ? t('Reading the output folder') : t('Images you generate will appear here')}</p>
}

export function Gallery() {
  const items = useGallery((s) => s.items)
  const selected = useGallery((s) => s.selected)
  const size = useGallery((s) => s.size)
  const news = useGallery((s) => s.news)
  const unread = useGallery((s) => s.filter.search.trim() ? s.options?.unread ?? 0 : 0)
  const inspector = useUi((s) => !!s.inspector.gallery)
  const ready = useEngine((s) => s.engine.status === 'ready')
  const [large, setLarge] = useState<{ fullScreen: boolean }>()
  const rows = useRef<TilesRow[]>([])
  const box = useRef<HTMLDivElement>(null)
  const isOpen = useRef(false)
  isOpen.current = !!large
  const order = items.findIndex((o) => o.key === selected)
  const item = items[order]

  useEffect(() => {
    if (!ready) return
    let time: ReturnType<typeof setTimeout> | undefined
    void refreshGallery()
    scanFolder()
    const drop = listenEvent((o) => {
      if (!galleryEvent(o)) return
      clearTimeout(time)
      time = setTimeout(() => {
        // Do not move the list under the user.
        if (isOpen.current || (box.current?.scrollTop ?? 0) > PEAK) useGallery.setState({ news: true })
        else void refreshGallery()
      }, EVENT_MS)
    })
    addEventListener('focus', scanFolder)
    return () => { clearTimeout(time); drop(); removeEventListener('focus', scanFolder) }
  }, [ready])

  const filter = useGallery((s) => s.filter)
  useEffect(() => { if (box.current) box.current.scrollTop = 0 }, [filter])

  const open = useCallback((o: ImageItem) => { selectFromGallery(o); setLarge({ fullScreen: false }) }, [])
  const menu = useCallback((e: React.MouseEvent, o: ImageItem) => { selectFromGallery(o); openMenu(e, imageMenu(o)) }, [])
  const goTo = (i: number | undefined) => {
    const o = i === undefined ? undefined : items[i]
    if (o) selectFromGallery(o)
    if (i !== undefined && i > items.length - LAST_LEFT) void hasMore()
  }
  const toTop = () => { if (box.current) box.current.scrollTop = 0; void refreshGallery() }

  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (large || layerOpen() || isWriting(e) || e.ctrlKey || e.altKey) return
      const target = e.target as HTMLElement
      if (target.closest('[role=radiogroup],input')) return
      if ((e.key === ' ' || e.key === 'Enter') && target.closest('button:not(.small)')) return
      const run = {
        ArrowLeft: () => goTo(order < 0 ? 0 : order - 1), ArrowRight: () => goTo(order + 1),
        ArrowUp: () => goTo(order < 0 ? 0 : verticalNeighbor(rows.current, order, -1)), ArrowDown: () => goTo(order < 0 ? 0 : verticalNeighbor(rows.current, order, 1)),
        ' ': () => item && open(item), Enter: () => item && open(item), F11: () => item && setLarge({ fullScreen: true }), f: () => item && void changeFavorite(item),
      }[e.key.length === 1 ? e.key.toLowerCase() : e.key]
      if (!run) return
      e.preventDefault()
      run()
    }
    addEventListener('keydown', press)
    return () => removeEventListener('keydown', press)
  })

  const location = { row: 0, column: order }
  const take = (k: Location) => items[k.column]
  const neighbor = (_k: Location, dRow: number, dColumn: number): Location | undefined => {
    const i = dRow ? verticalNeighbor(rows.current, _k.column, dRow) : _k.column + dColumn
    return i !== undefined && items[i] ? { row: 0, column: i } : undefined
  }
  const name = (k: Location) => { const o = take(k); return o ? fileTitle(o.image) : '' }

  return (
    <div className="body">
      <div className="content gallery">
        <Tools />
        {unread > 0 && <p className="gallery-note">{tn(unread, 'The prompt of {n} image has not been read yet. It joins the search once read.', 'The prompts of {n} images have not been read yet. They join the search as they are read.', { n: unread.toLocaleString(language()) })}</p>}
        <div className="gallery-body">
          {items.length ? <ThumbGrid items={items} selected={selected} size={size} rowRef={rows} boxRef={box} onNearEnd={hasMore} onSelect={selectFromGallery} onOpen={open} onMenu={menu} /> : <EmptyGallery />}
          {news && !large && <button type="button" className="gallery-new" onClick={toTop}><ArrowUp size={14} />{t('Folder changed, refresh')}</button>}
        </div>
      </div>
      {inspector && (
        <aside className="inspector"><div className="inspector-inner"><div className="inspector-body">
          {item ? <><ImageActions key={item.key} item={item} /><ImageDetails key={`${item.key}-info`} item={item} /></> : <p className="empty">{t('No image selected')}</p>}
        </div></div></aside>
      )}
      {large && item && (
        <Viewer location={location} take={take} neighbor={neighbor} name={name} fullScreen={large.fullScreen} onClose={() => setLarge(undefined)} onLocation={(k) => goTo(k.column)}
          title={<><b>{name(location)}</b><span>{folder(item.image)}</span></>} onMenu={(e, o) => openMenu(e, imageMenu(o, () => setLarge(undefined)))}
          actions={<ImageActions item={item} close={() => setLarge(undefined)} />} extraKeys={[{ shortcut: 'f', name: t('Add to favorites'), run: () => { void changeFavorite(item); return isFavorite(item.image) ? t('Removed from favorites') : t('Added to favorites') } }]}
          right={<span>{[`${order + 1}/${useGallery.getState().total ?? items.length}`, item.seed !== null && t('Seed {seed}', { seed: item.seed }), sizeText(item.width, item.height)].filter(Boolean).join(', ')}</span>} />
      )}
    </div>
  )
}
