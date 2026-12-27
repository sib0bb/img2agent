import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { api } from '../api/client'
import type { BackupStatus, BackupRecord } from '../api/types'
import { notify, attempt } from '../state/notification'
import { useEngine } from '../state/engine'
import { dateTime, number } from '../shared/format'
import { Button, Row } from '../shared/Controls'
import { askApproval } from '../shared/Layer'
import { History } from '../characters/History'
import { SettingText, SettingCount, TestResult, useTest } from './parts'
import { t } from '../i18n'

const VISIBLE = 6
const sizeText = (b: number) => b > 1e6 ? `${number(b / 1e6, 1)} MB` : `${Math.max(1, Math.round(b / 1000))} KB`

export function Backup() {
  const [d, setD] = useState<BackupStatus>()
  const [all, setAll] = useState(false)
  const [running, setRunning] = useState(false)
  const address = useEngine((s) => s.settings?.backup_git_url)
  const warnings = useEngine((s) => s.status?.warnings)
  const read = useCallback(() => void attempt(() => api('GET /backup')).then((x) => { if (x) setD(x) }), [])
  useEffect(read, [read, address])
  const test = useTest(async () => ({ ok: true, text: (await api('POST /backup/test', { body: { address: address ?? '' } })).message }))

  async function backUp(send: boolean) {
    setRunning(true)
    const x = await attempt(() => api('POST /backup', { query: { send } }))
    setRunning(false)
    if (x) { setD(x); notify(send ? t('Backed up and sent') : t('Backed up')) } else read()
  }
  async function restore(y: BackupRecord) {
    if (!await askApproval({ title: t('Restore the backup from {time}?', { time: dateTime(y.time) }), text: t('Characters, settings and tests go back to that backup. The current state is backed up first. Images are not touched.'), yes: t('Restore') })) return
    if (await attempt(() => api('POST /backup/{name}/restore', { path: { name: y.name } }))) notify(t('Restoring the backup'))
  }
  async function uploadRemote() {
    if (!await askApproval({ title: t('Restore the backup in the repository?'), text: t('Characters, settings and tests go back to the last backup in the repository. The current state is backed up first. LoRAs and images are not part of the backup. A GitHub sign-in window may open the first time.'), yes: t('Restore') })) return
    setRunning(true)
    if (await attempt(() => api('POST /backup/remote', { body: { address: address ?? '' } }))) notify(t('Backup downloaded, restoring it'))
    setRunning(false)
  }
  return (
    <>
      {warnings?.map((u) => <p key={u} className="row-warning"><AlertTriangle size={14} /><span>{u}</span></p>)}
      <div className="box">
        <Row name={t('Last backup')}><span className="value">{d?.backups[0] ? dateTime(d.backups[0].time) : d && t('None yet')}</span><Button disabled={running} onClick={() => void backUp(false)}>{t('Back up now')}</Button></Row>
        <SettingCount field="backup_count" name={t('Backups to keep')} min={1} max={200} />
      </div>
      <h3>{t('Restore points')}</h3>
      <div className="box">
        {d?.backups.slice(0, all ? undefined : VISIBLE).map((y) => <Row key={y.name} name={dateTime(y.time)} note={sizeText(y.size)}><Button onClick={() => void restore(y)}>{t('Restore')}</Button></Row>)}
        {d && !d.backups.length && <p className="empty">{t('No backups yet')}</p>}
        {!all && (d?.backups.length ?? 0) > VISIBLE && <Button kind="plain" onClick={() => setAll(true)}>{t('Show all ({n})', { n: d!.backups.length })}</Button>}
      </div>
      <h3>{t('Remote backup (data only)')}</h3>
      <div className="box">
        <SettingText field="backup_git_url" name={t('Git repository')} note={t('Keeps an online copy of your data; use a private repository')} placeholder="https://github.com/…">{(text) => <Button disabled={!text.trim() || text.trim() !== address} onClick={() => void test.start()}>{t('Test')}</Button>}</SettingText>
        <TestResult result={test.result} />
        {address && <Row name={d?.git_pending ? t('Waiting to be sent') : t('Last sent')} note={d?.git_message}><span className="value">{d?.git_last ? dateTime(d.git_last) : t('None yet')}</span><Button disabled={running} onClick={() => void backUp(true)}>{t('Send now')}</Button></Row>}
        {address && <Row name={t('Backup in the repository')} note={t('To pick up where you left off on a new computer')}><Button disabled={running} onClick={() => void uploadRemote()}>{running ? t('Please wait') : t('Restore…')}</Button></Row>}
      </div>
      <h3>{t('Recent changes')}</h3>
      <div className="box filled"><History /></div>
    </>
  )
}
