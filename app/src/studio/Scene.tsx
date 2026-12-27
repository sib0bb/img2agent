import { useEffect, useState, type DragEvent } from 'react'
import { ImagePlus, Power } from 'lucide-react'
import { useProgress } from '../state/progress'
import { startComfy, useEngine } from '../state/engine'
import { UpscalePopover, imageMenu } from '../image/Actions'
import { sceneUrl, type ImageItem } from '../image/item'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { useSize } from '../shared/hooks'
import { openMenu } from '../shared/Layer'
import { takeForUpscale, useDropped } from './dropped'
import type { Visible } from './visible'
import { GetStarted } from './GetStarted'
import { t } from '../i18n'

/** The live frame, or the last finished image of the job. Only this renders on every step. */
function LiveFrame({ job_id, item }: { job_id: string; item?: ImageItem }) {
  const frame = useProgress((s) => s.frame?.job_id === job_id ? s.frame.address : undefined)
  // If the frame is older than the finished image (the next one has not started), the finished image wins.
  const [whenDone, setWhenDone] = useState<string>()
  useEffect(() => setWhenDone(useProgress.getState().frame?.address), [item?.key])
  const show = frame && frame !== whenDone ? frame : item && sceneUrl(item)
  return show ? <img src={show} alt="" draggable={false} data-live={show === frame ? 'frame' : 'completed'} /> : <span className="scene-pending" />
}

function EmptyScene({ loading, checklist }: { loading: boolean; checklist: boolean }) {
  const comfy = useEngine((s) => s.comfy.status)
  if (loading) return null
  if (checklist) return <GetStarted />
  return comfy === 'closed'
    ? <div className="empty"><p>{t('ComfyUI not running')}</p><Button kind="main" icon={Power} onClick={() => void startComfy()}>{t('Start ComfyUI')}</Button></div>
    : <p className="empty">{comfy === 'starting' ? t('Starting ComfyUI') : t('Your first image will appear here')}</p>
}

/** The image at the largest size that fits. Images dropped here go to upscale. */
export function Scene({ visible, loading, checklist, onOpen }: { visible: Visible; loading: boolean; checklist: boolean; onOpen: () => void }) {
  const { item, job, live } = visible
  const [box, size] = useSize<HTMLDivElement>()
  const [over, setOver] = useState(false)
  const dropped = useDropped((s) => s.dropped)
  const close = () => useDropped.setState({ dropped: undefined })
  const w = item?.width ?? 832
  const h = item?.height ?? 1216
  const ratio = Math.max(0, Math.min(size.w / w, size.h / h))
  const style = { width: Math.floor(w * ratio), height: Math.floor(h * ratio) }
  function drop(e: DragEvent) {
    setOver(false)
    const files = [...e.dataTransfer.files]
    if (!files.length) return
    e.preventDefault()
    e.stopPropagation()
    void takeForUpscale(files, { x: e.clientX - 166, y: e.clientY, w: 0, h: 0 })
  }
  return (
    <div className={cx('scene', over && 'over')} ref={box} onDrop={drop} onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false) }}
      onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); e.stopPropagation(); setOver(true) } }}>
      {live && job ? <div className="border live" style={style}><LiveFrame job_id={job.id} item={item} /></div>
        : item ? <button type="button" className="border" style={style} aria-label={t('Show larger')} onClick={onOpen} onContextMenu={(e) => openMenu(e, imageMenu(item))}><img key={item.key} src={sceneUrl(item)} alt={item.prompt} draggable={false} /></button>
          : <EmptyScene loading={loading} checklist={checklist} />}
      {over && <div className="drop-place"><ImagePlus size={26} strokeWidth={1.5} />{t('Drop to upscale')}</div>}
      {dropped && <UpscalePopover {...dropped} onClose={close} onStarted={close} />}
    </div>
  )
}
