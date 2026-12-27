import { useEffect, useState } from 'react'
import { Copy } from 'lucide-react'
import { api } from '../api/client'
import type { ImageInfo } from '../api/types'
import { attempt } from '../state/notification'
import { findVariant, variantCharacter, fullTitle, useCharacters } from '../state/characters'
import { t } from '../i18n'
import { sizeText, fileName, number, dateTime } from '../shared/format'
import { Button } from '../shared/Controls'
import { copy } from './Actions'
import type { ImageItem } from './item'

/** Character, seed, settings and prompt of the selected image in the inspector. */
export function ImageDetails({ item }: { item: ImageItem }) {
  const [b, setB] = useState<ImageInfo>()
  const list = useCharacters((s) => s.list)
  useEffect(() => {
    let valid = true
    void attempt(() => api('GET /image-info', { query: { image: item.image } })).then((x) => { if (valid) setB(x) })
    return () => { valid = false }
  }, [item.image])
  if (!b) return <p className="empty">{t('Reading')}</p>
  const k = variantCharacter(list, b.variant_id)
  const s = findVariant(list, b.variant_id)
  const rows: [string, string][] = [
    [t('Character'), k && s ? fullTitle(k, s) : t('Not saved')], [t('Seed'), b.seed === null ? '' : String(b.seed)], [t('Size'), sizeText(b.width, b.height)],
    [t('Steps and CFG'), b.steps === null ? '' : `${b.steps}, ${number(b.cfg ?? 0)}`], [t('Sampler'), [b.sampler, b.scheduler].filter(Boolean).join(', ')],
    [t('Model'), b.model ? fileName(b.model).name : ''], [t('Date'), dateTime(b.time)], [t('File'), b.image], [t('Scene'), b.extra || b.prompt],
  ]
  return (
    <>
      <dl className="info">{rows.filter(([, d]) => d).map(([name, d]) => <div key={name}><dt>{name}</dt><dd>{d}</dd></div>)}</dl>
      <div className="side-by-side"><Button icon={Copy} onClick={() => void copy(b.extra || b.prompt, t('Scene'))}>{t('Copy scene')}</Button><Button icon={Copy} onClick={() => void copy(b.prompt, t('Prompt'))}>{t('Copy full prompt')}</Button></div>
    </>
  )
}
