// ComfyUI status, in the same place on every screen. When closed, one click starts it.
import { Power } from 'lucide-react'
import { goToSetting } from '../state/ui'
import { startComfy, useEngine } from '../state/engine'
import { cx } from '../shared/format'
import { t } from '../i18n'

export const COMFY_TEXT = { open: t('ComfyUI connected'), closed: t('ComfyUI not running'), starting: t('Starting ComfyUI'), unknown: t('Looking for ComfyUI') }

export function ComfyStatusRow({ narrow }: { narrow: boolean }) {
  const comfy = useEngine((s) => s.comfy)
  const engine = useEngine((s) => s.engine.status)
  const status = engine === 'ready' ? comfy.status : 'unknown'
  const text = engine === 'ready' ? COMFY_TEXT[status] : engine === 'starting' || engine === 'waiting' ? t('Getting ready') : t('Waiting for the engine')
  const closed = status === 'closed'
  return (
    <button type="button" className={cx('comfy', status, narrow && 'narrow')} data-comfy={status} data-hint={narrow ? closed ? t('Start ComfyUI') : text : closed ? comfy.message : undefined}
      aria-label={closed ? t('ComfyUI not running. Start') : text} onClick={() => closed ? void startComfy() : goToSetting('comfy')}>
      <i />{!narrow && <><span>{text}</span>{closed && <b><Power size={13} />{t('Start')}</b>}</>}
    </button>
  )
}
