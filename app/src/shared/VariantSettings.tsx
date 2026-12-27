// Model, size, steps, CFG, sampler: the same fields for a variant and a template, saved at once.
import { useState } from 'react'
import type { Variant, VariantChanges } from '../api/types'
import { attempt } from '../state/notification'
import { useEngine } from '../state/engine'
import { sizeText, fileName } from './format'
import { PRESET_SIZES } from './resolution'
import { Slider, List, Row, NumberField } from './Controls'
import { useInstantNumber } from './hooks'
import { t } from '../i18n'

const CUSTOM = 'custom'
/** Keep the current value visible when it is not in the list (file gone, ComfyUI closed). */
const combine = (list: string[], now: string | null) => now && !list.includes(now) ? [now, ...list] : list

export function VariantSettings({ variant, save }: { variant: Variant; save: (d: VariantChanges) => Promise<unknown> }) {
  const { models, samplers, schedulers } = useEngine((s) => s.options)
  const write = (d: VariantChanges) => void attempt(() => save(d))
  const [steps, writeStep] = useInstantNumber(variant.steps, (v) => save({ steps: v }))
  const [cfg, writeCfg] = useInstantNumber(variant.cfg, (v) => save({ cfg: v }))
  const size = sizeText(variant.width, variant.height)
  const ready = PRESET_SIZES.some((b) => sizeText(b.w, b.h) === size)
  const [custom, setCustom] = useState(false)
  function selectSize(v: string) {
    if (v === CUSTOM) { setCustom(true); return }
    const [w, h] = v.split('×').map(Number)
    setCustom(false)
    write({ width: w, height: h })
  }
  return (
    <div>
      {variant.model !== null && <Row name={t('Model')}><List label={t('Model')} value={variant.model} options={combine(models[variant.family] ?? [], variant.model).map((m) => [m, fileName(m).name])} onChange={(v) => write({ model: v })} /></Row>}
      {size && <Row name={t('Resolution')}><List label={t('Resolution')} value={custom || !ready ? CUSTOM : size} onChange={selectSize} options={[...PRESET_SIZES.map((b): [string, string] => [sizeText(b.w, b.h), `${sizeText(b.w, b.h)}, ${b.name}`]), [CUSTOM, ready ? t('Custom') : t('{size}, custom', { size })]]} /></Row>}
      {size && (custom || !ready) && (
        <Row name={t('Size')}>
          <NumberField label={t('Width')} step={8} min={64} max={4096} value={variant.width} onChange={(v) => v && write({ width: Math.round(v / 8) * 8 })} /><span className="value">×</span>
          <NumberField label={t('Height')} step={8} min={64} max={4096} value={variant.height} onChange={(v) => v && write({ height: Math.round(v / 8) * 8 })} />
        </Row>
      )}
      {variant.steps !== null && <Row name={t('Steps')}><Slider label={t('Steps')} min={1} max={50} step={1} value={steps} onChange={writeStep} /><NumberField label={t('Steps value')} min={1} max={150} value={steps} onChange={(v) => v && writeStep(v)} /></Row>}
      {variant.cfg !== null && <Row name="CFG"><Slider label="CFG" min={0} max={12} step={0.1} value={cfg} onChange={writeCfg} /><NumberField label={t('CFG value')} step={0.1} max={30} value={cfg} onChange={(v) => v !== undefined && writeCfg(v)} /></Row>}
      {variant.sampler !== null && <Row name={t('Sampler')}><List label={t('Sampler')} value={variant.sampler} options={combine(samplers, variant.sampler)} onChange={(v) => write({ sampler: v })} /></Row>}
      {variant.scheduler !== null && <Row name={t('Scheduler')}><List label={t('Scheduler')} value={variant.scheduler} options={combine(schedulers, variant.scheduler)} onChange={(v) => write({ scheduler: v })} /></Row>}
      {variant.clip_skip !== null && <Row name="CLIP skip"><NumberField label="CLIP skip" min={-12} max={12} value={variant.clip_skip} onChange={(v) => v !== undefined && write({ clip_skip: Math.round(v) })} /></Row>}
    </div>
  )
}
