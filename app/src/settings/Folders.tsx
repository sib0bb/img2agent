import { useEffect, useState } from 'react'
import { AlertTriangle, FolderOpen, RotateCcw } from 'lucide-react'
import { api } from '../api/client'
import { shell } from '../api/shell'
import type { Settings, FolderStatus, ShowFolder } from '../api/types'
import { notify, attempt, notifyError } from '../state/notification'
import { writeSetting, readTrainings, useEngine } from '../state/engine'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { t } from '../i18n'

type Field = Extract<keyof Settings, `${string}_folder`>
/** relative: stored as a path inside the LoRA folder */
const FOLDERS: { field: Field; name: string; empty: string; relative?: boolean }[] = [
  { field: 'output_folder', name: t('Output'), empty: t('Found once ComfyUI has been started') },
  { field: 'lora_folder', name: t('LoRAs'), empty: t('Found once ComfyUI has been started') },
  { field: 'training_folder', name: t('Training epochs'), empty: t('Not chosen. Needed to compare the epochs of a LoRA you trained'), relative: true },
  { field: 'trial_folder', name: t('LoRAs to try'), empty: t('Not chosen. LoRAs in this folder are listed first in Lab'), relative: true },
  { field: 'dataset_folder', name: t('Datasets'), empty: t('Not chosen') },
  { field: 'grid_folder', name: t('Saved grids'), empty: t('Desktop') },
]

/** Path of the selected folder inside the root; undefined when it is outside. */
export function innerPath(root: string, selected: string): string | undefined {
  const plain = (s: string) => s.replace(/\//g, '\\').replace(/\\+$/, '')
  const k = plain(root)
  const s = plain(selected)
  return k && s.toLowerCase().startsWith(k.toLowerCase() + '\\') ? s.slice(k.length + 1) : undefined
}

export function Folders() {
  const settings = useEngine((s) => s.settings)
  const [statuses, setStatuses] = useState<FolderStatus[]>([])
  useEffect(() => { void attempt(() => api('GET /folders')).then((d) => setStatuses(d ?? [])) }, [settings])
  const [data, setData] = useState('')
  useEffect(() => { void attempt(() => api('GET /llm')).then((l) => setData(l?.folder ?? '')) }, [])
  const lora = statuses.find((d) => d.field === 'lora_folder')

  async function write(field: Field, value: string) {
    try {
      await writeSetting({ [field]: value })
      if (field === 'training_folder' || field === 'lora_folder') void readTrainings()
    } catch (h) { notifyError(h) }
  }
  async function select(k: (typeof FOLDERS)[number], current: string) {
    // If the folder is gone, the dialog opens at the LoRA folder.
    const selected = await shell.chooseFolder(k.name, current || lora?.path || '')
    if (!selected) return
    if (!k.relative) { await write(k.field, selected); return }
    const inner = innerPath(lora?.path ?? '', selected)
    if (inner) await write(k.field, inner)
    else notify(t('This folder must be inside the LoRA folder.'), { hint: lora?.path ?? '', error: true })
  }
  return (
    <div className="box">
      {FOLDERS.map((k) => {
        const d = statuses.find((x) => x.field === k.field)
        const gone = !!d?.path && !d.exists
        return (
          <div key={k.field} className={cx('folder-row', gone && 'none')}>
            <div><span>{k.name}</span><small title={d?.path}>{d ? d.path || k.empty : ''}</small>{gone && <small className="error-text" role="alert"><AlertTriangle size={13} />{t('Folder not found. It may have been renamed or moved')}</small>}</div>
            {d?.path && d.exists && <Button icon={FolderOpen} hint={t('Open folder')} onClick={() => void attempt(() => api('POST /show-in-folder', { body: { place: k.field.replace('_folder', '') as ShowFolder['place'] } }))} />}
            {d && !d.automatic && settings?.[k.field] && !k.relative && k.field !== 'dataset_folder' && <Button icon={RotateCcw} hint={t('Use the folder found automatically')} onClick={() => void write(k.field, '')} />}
            <Button kind={gone ? 'main' : undefined} onClick={() => void select(k, gone ? '' : d?.path ?? '')}>{gone ? t('Find folder') : d?.path ? t('Change') : t('Choose')}</Button>
          </div>
        )
      })}
      <div className="folder-row">
        <div><span>{t('img2agent data')}</span><small title={data}>{data}</small></div>
        <Button icon={FolderOpen} hint={t('Open folder')} name={t('Open data folder')} onClick={() => void attempt(() => api('POST /show-in-folder', { body: { place: 'data' } }))} />
        <Button name={t('Change data folder')} onClick={() => void shell.chooseData()}>{t('Change')}</Button>
      </div>
    </div>
  )
}
