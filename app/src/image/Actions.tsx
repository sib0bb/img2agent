// Image actions: toolbar, context menu, upscale and variation popovers. The same on every screen.
import { useEffect, useState } from 'react'
import { ArrowUpRight, Copy, FlaskConical, FolderOpen, MoreHorizontal, Sprout, Star, Wand2, ZoomIn } from 'lucide-react'
import { api } from '../api/client'
import type { UpscaleInfo, UpscaleRequest, VariationRequest } from '../api/types'
import { goToArea } from '../state/ui'
import { notify, attempt } from '../state/notification'
import { addImageToTest } from '../state/lab'
import { favoriteEvent } from '../state/jobs'
import { useEngine } from '../state/engine'
import { started, useSeed, moveToStudio } from '../state/studio'
import { t, tn } from '../i18n'
import { number, sizeText } from '../shared/format'
import { Counted, Button, Slider, Row, NumberField, Segmented } from '../shared/Controls'
import { Popover, takeAnchor, type Anchor, type MenuItem } from '../shared/Layer'
import { openMenu } from '../shared/Layer'
import { isFavorite, type ImageItem } from './item'

export async function changeFavorite(o: ImageItem): Promise<void> {
  const s = await attempt(() => api('POST /favorite', { body: { image: o.image } }))
  if (s) favoriteEvent({ old: o.image, image: s.image, favorite: isFavorite(s.image) })
}

/** what: name of the copied thing, for the notice */
export async function copy(text: string, what: string): Promise<void> {
  await navigator.clipboard.writeText(text)
  notify(t('{name} copied', { name: what }))
}

const showInFolder = (o: ImageItem) => void attempt(() => api('POST /show-in-folder', { body: { place: 'image', name: o.image } }))

/** close: when leaving the viewer for the Studio */
function others(o: ImageItem, close?: () => void): MenuItem[] {
  return [
    { name: t('Open in Studio'), icon: ArrowUpRight, run: () => { close?.(); void moveToStudio(o) } },
    ...(o.seed !== null ? [{ name: t('Use this seed'), icon: Sprout, run: () => { close?.(); useSeed(o); goToArea('studio') } }] : []),
    { name: t('Copy prompt'), icon: Copy, run: () => void attempt(async () => copy((await api('GET /image-info', { query: { image: o.image } })).prompt, t('Prompt'))) },
    '-', { name: t('Show in folder'), icon: FolderOpen, run: () => showInFolder(o) },
  ]
}

export const imageMenu = (o: ImageItem, close?: () => void): MenuItem[] => [
  { name: isFavorite(o.image) ? t('Remove from favorites') : t('Add to favorites'), icon: Star, run: () => void changeFavorite(o) },
  { name: t('Add to test'), icon: FlaskConical, run: () => void addImageToTest(o) }, ...others(o, close),
]

export function ImageActions({ item, close }: { item: ImageItem; close?: () => void }) {
  const [open, setOpen] = useState<{ what: 'upscale' | 'variation'; anchor: Anchor }>()
  const favorite = isFavorite(item.image)
  const button = (what: 'upscale' | 'variation') => ({
    active: open?.what === what, onClick: (e: React.MouseEvent<HTMLButtonElement>) => setOpen(open?.what === what ? undefined : { what, anchor: takeAnchor(e) }),
  })
  const finished = () => { setOpen(undefined); close?.() }
  return (
    <div className="g-actions" role="toolbar" aria-label={t('Image actions')}>
      <Button icon={ZoomIn} {...button('upscale')}>{t('Upscale')}</Button>
      <Button icon={Wand2} {...button('variation')}>{t('Variations')}</Button>
      <Button icon={FlaskConical} onClick={() => void addImageToTest(item)}>{t('Add to test')}</Button>
      <Button icon={Star} fullIcon={favorite} className={favorite ? 'favorite' : ''} onClick={() => void changeFavorite(item)}>{favorite ? t('Favorited') : t('Favorite')}</Button>
      <Button icon={MoreHorizontal} onClick={(e) => openMenu(e, others(item, close))}>{t('More')}</Button>
      {open?.what === 'upscale' && <UpscalePopover anchor={open.anchor} items={[item]} onClose={() => setOpen(undefined)} onStarted={finished} />}
      {open?.what === 'variation' && <VariationPopover anchor={open.anchor} item={item} onClose={() => setOpen(undefined)} onStarted={finished} />}
    </div>
  )
}

type Method = NonNullable<UpscaleRequest['method']>
const METHODS: { value: Method; name: string }[] = [{ value: 'esrgan', name: t('Enlarge') }, { value: 'hires', name: t('Hires fix') }, { value: 'face', name: t('Fix face') }]
const FACTORS: Record<Method, number[]> = { esrgan: [1.5, 2, 4], hires: [1.5, 2], face: [1.5, 2, 4] }
const DEFAULT_STRENGTH: Record<Method, number> = { esrgan: 0, hires: 0.4, face: 0.4 }

/** Says up front why a method cannot be used: something missing in ComfyUI, or the image itself. */
function useAvailability(items: ImageItem[]) {
  const comfy = useEngine((s) => s.comfy.status)
  const [ability, setAbility] = useState<Record<string, Record<string, string>[]>>()
  const [info, setInfo] = useState<UpscaleInfo[]>()
  const names = items.map((o) => o.image).join('|')
  useEffect(() => {
    setAbility(undefined)
    if (comfy === 'open') void api('GET /upscale/ability').then(setAbility, () => undefined)
  }, [comfy])
  useEffect(() => {
    let valid = true
    void attempt(() => Promise.all(names.split('|').map((image) => api('GET /upscale/info', { query: { image } })))).then((b) => { if (valid) setInfo(b ?? []) })
    return () => { valid = false }
  }, [names])
  return {
    info,
    block(y: Method): string {
      const missing = ability?.[y]?.[0]
      if (missing) return `${missing.missing}. ${missing.solution}`
      const undrawable = y === 'esrgan' ? undefined : info?.find((b) => !b.redrawable)
      return undrawable ? `${items.length > 1 ? `${undrawable.name}: ` : ''}${undrawable.reason}` : ''
    },
  }
}

export function UpscalePopover({ anchor, items, onClose, onStarted }: { anchor: Anchor; items: ImageItem[]; onClose: () => void; onStarted: () => void }) {
  const [method, setMethod] = useState<Method>('hires')
  const [factor, setFactor] = useState<number>()
  const [strength, setStrength] = useState(DEFAULT_STRENGTH.hires)
  const [sending, setSending] = useState(false)
  const { info, block } = useAvailability(items)
  const reason = block(method)
  const auto = method === 'hires' ? info?.[0]?.auto_factor ?? 1.5 : 2
  const selectedFactor = factor && FACTORS[method].includes(factor) ? factor : auto
  async function start() {
    setSending(true)
    const s = await attempt(() => api('POST /upscale', { body: { images: items.map((o) => o.image), method, factor: selectedFactor, strength: method === 'esrgan' ? undefined : strength } }))
    setSending(false)
    if (!s?.job) return
    started(s.job)
    goToArea('studio')
    onStarted()
  }
  return (
    <Popover anchor={anchor} onClose={onClose} width={332} className="fill" name={t('Upscale')}>
      {items.length > 1 && <b>{tn(items.length, '{n} image', '{n} images')}</b>}
      <Segmented label={t('Method')} value={method} onChange={(y) => { setMethod(y); setStrength(DEFAULT_STRENGTH[y]) }} options={METHODS} />
      <div>
        <Row name={t('Scale')}><Segmented small label={t('Scale')} value={String(selectedFactor)} onChange={(k) => setFactor(Number(k))} options={FACTORS[method].map((k) => ({ value: String(k), name: `${number(k)}×` }))} /></Row>
        {method !== 'esrgan' && <Row name={t('Strength')}><Slider label={t('Strength')} min={0.1} max={0.8} step={0.05} value={strength} onChange={setStrength} reset={() => setStrength(DEFAULT_STRENGTH[method])} /><NumberField label={t('Strength value')} step={0.05} max={1} value={strength} onChange={(v) => v !== undefined && setStrength(v)} /></Row>}
        {items.length === 1 && <Row name={t('Output')}><span className="value">{sizeText(Math.round(items[0].width * selectedFactor), Math.round(items[0].height * selectedFactor))}</span></Row>}
      </div>
      {reason && <p className="warning-text" role="alert">{reason}</p>}
      <Button kind="main" className="full" disabled={!!reason || sending} onClick={() => void start()}>{t('Start upscale')}</Button>
    </Popover>
  )
}

type Similarity = NonNullable<VariationRequest['similarity']>

function VariationPopover({ anchor, item, onClose, onStarted }: { anchor: Anchor; item: ImageItem; onClose: () => void; onStarted: () => void }) {
  const [count, setCount] = useState(4)
  const [similarity, setSimilarity] = useState<Similarity>('similar')
  async function start() {
    const s = await attempt(() => api('POST /variation', { body: { image: item.image, count, similarity } }))
    if (!s?.job) return
    started(s.job)
    goToArea('studio')
    onStarted()
  }
  return (
    <Popover anchor={anchor} onClose={onClose} width={300} className="fill" name={t('Variations')}>
      <Segmented label={t('Similarity')} value={similarity} onChange={setSimilarity} options={[{ value: 'very-similar', name: t('Very similar') }, { value: 'similar', name: t('Similar') }, { value: 'free', name: t('Free') }]} />
      <Row name={t('Count')}><Counted value={count} max={8} onChange={setCount} /></Row>
      <Button kind="main" className="full" onClick={() => void start()}>{tn(count, 'Generate {n} variation', 'Generate {n} variations')}</Button>
    </Popover>
  )
}
