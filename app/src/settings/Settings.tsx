import { useEffect, useState, type ReactNode } from 'react'
import { api } from '../api/client'
import { shell } from '../api/shell'
import type { JobSummary, LlmLink } from '../api/types'
import { useUi, type SettingSection } from '../state/ui'
import { chooseProgram } from '../state/setup'
import { notify, attempt } from '../state/notification'
import { llmName } from '../state/jobs'
import { writeSetting, startComfy, restartComfy, useEngine } from '../state/engine'
import { LANGUAGES, isLanguage, language, t, tn } from '../i18n'
import { cx, fileName, dateTime } from '../shared/format'
import { LinkButton, Button, Label, List, Row, Segmented } from '../shared/Controls'
import { askApproval } from '../shared/Layer'
import { copy } from '../image/Actions'
import { COMFY_TEXT } from '../shell/ComfyStatus'
import { SETTING_SECTIONS } from './sections'
import { Folders } from './Folders'
import { SettingKey, SettingText, SettingCount, TestResult, useTest } from './parts'
import { Templates } from './Templates'
import { Backup } from './Backup'
import { SetupCheck } from './SetupCheck'

function Comfy() {
  const comfy = useEngine((s) => s.comfy)
  const settings = useEngine((s) => s.settings)
  const [running, setRunning] = useState(false)
  const address = settings?.comfy_address
  const test = useTest(async () => { const s = await api('POST /comfy/test'); return { ok: s.open, text: s.open ? t('Answered in {ms} ms', { ms: s.ms ?? 0 }) : s.message || t('No answer') } })
  async function restart() {
    setRunning(true)
    let s = await restartComfy(false)
    if (s === 'job_running' && await askApproval({ title: t('ComfyUI is generating'), text: t('If you restart it now, the current image is lost. The queue pauses and you can resume it later.'), yes: t('Restart anyway'), danger: true })) s = await restartComfy(true)
    if (s === 'ok') notify(t('ComfyUI restarted'))
    setRunning(false)
  }
  return (
    <>
      <div className="box">
        <Row name={t('Status')}><span className={cx('status-mark', comfy.status === 'open' ? 'good' : comfy.status === 'closed' ? 'bad' : 'waiting')}><i />{COMFY_TEXT[comfy.status]}</span>
          {comfy.status === 'closed' && <Button kind="main" onClick={() => void startComfy()}>{t('Start')}</Button>}
          {comfy.status === 'open' && <Button disabled={running} onClick={() => void restart()}>{t('Restart')}</Button>}</Row>
        {comfy.status === 'closed' && comfy.message && <Row name={t('Reason')}><span className="value shorten" title={comfy.message}>{comfy.message}</span></Row>}
        {comfy.status === 'open' && comfy.gpu && <Row name={t('Graphics card')}><span className="value">{comfy.gpu}</span></Row>}
      </div>
      <div className="box">
        <SettingText field="comfy_address" name={t('Address')} note={t('Leave empty to find ComfyUI on this computer')} placeholder={t('Automatic')}>{(text) => <Button disabled={text.trim() !== address} onClick={() => void test.start()}>{t('Test')}</Button>}</SettingText>
        <TestResult result={test.result} />
        <Row name={t('Program')}><span className="value shorten" title={settings?.comfy_launcher}>{settings?.comfy_launcher ? fileName(settings.comfy_launcher).name : t('Automatic')}</span>
          {settings?.comfy_launcher && <LinkButton onClick={() => void attempt(() => writeSetting({ comfy_launcher: '' }))}>{t('Reset')}</LinkButton>}
          <Button onClick={() => void chooseProgram()}>{t('Choose')}</Button></Row>
        <SettingKey field="comfy_auto_start" name={t('Start automatically when generating')} />
      </div>
      <SetupCheck />
    </>
  )
}

const Generation = () => (
  <>
    <div className="box"><SettingKey field="live_preview" name={t('Live preview')} /><SettingKey field="notification" name={t('Notify when a job finishes')} note={t('While the window is hidden')} /></div>
    <div className="box"><SettingCount field="timeout" name={t('Time limit per image (seconds)')} step={60} min={10} max={86400} /><SettingCount field="error_limit" name={t('Stop after errors in a row')} note={t('0: never stop')} min={0} max={100} /></div>
  </>
)

function Llm() {
  const open = useEngine((s) => s.settings?.llm_enabled)
  const [jobs, setJobs] = useState<JobSummary[]>()
  const [connection, setConnection] = useState<LlmLink>()
  useEffect(() => { void attempt(() => api('GET /jobs', { query: { source: 'llm', count: 8 } })).then((l) => setJobs(l ?? [])); void attempt(() => api('GET /llm')).then(setConnection) }, [])
  const last = jobs?.[0]
  return (
    <>
      <div className="box">
        <SettingKey field="llm_enabled" name={t('Agent access')} note={t('Lets an AI agent such as Claude use this app')} />
        {open && <Row name={t('Status')}><span className="status-mark good"><i />{last ? t('Ready. Last job: {agent}, {time}', { agent: llmName(last.source), time: dateTime(last.created) }) : t('Ready')}</span></Row>}
      </div>
      {open && (
        <>
          <div className="box">
            <SettingCount field="approval_limit" name={t('Images without approval')} note={t('Larger jobs wait for your approval. 0: no limit')} min={0} max={5000} />
            <SettingKey field="llm_can_edit_characters" name={t('Can add and edit characters')} /><SettingKey field="llm_can_edit_templates" name={t('Can change templates')} />
            <Row name={t('Can delete characters')}><span className="value">{t('Never')}</span></Row>
          </div>
          <div className="box">
            <Row name={t('Agent folder')} note={t('Open it in Claude Code or a similar app')}><span className="value shorten" title={connection?.folder}>{connection?.folder}</span>
              <Button onClick={() => void attempt(() => api('POST /show-in-folder', { body: { place: 'data' } }))}>{t('Open agent folder')}</Button></Row>
            <Row name={t('Guide')} note={t('For chats that cannot read the folder: paste it there')}><Button onClick={() => void attempt(() => api('GET /guide')).then((r) => { if (r) void copy(r.main, t('Guide')) })}>{t('Copy guide')}</Button></Row>
            <Row name="MCP" note={t('For apps that support MCP: paste into their settings')}><Button disabled={!connection} onClick={() => { if (connection) void copy(connection.mcp, t('MCP configuration')) }}>{t('Copy configuration')}</Button></Row>
          </div>
          <h3>{t('Recent agent jobs')}</h3>
          <div className="box filled">
            <div className="history">{jobs?.map((i) => <div key={i.id}><span title={i.message}><b>{tn(i.total, '{title}, {n} image', '{title}, {n} images', { title: i.title })} <Label>{llmName(i.source)}</Label></b><small>{[dateTime(i.created), i.missing ? tn(i.missing, '{n} image missing', '{n} images missing') : t('completed')].join(', ')}</small></span></div>)}</div>
            {jobs && !jobs.length && <p className="empty">{t('No agent jobs yet')}</p>}
          </div>
        </>
      )}
    </>
  )
}

function View() {
  const theme = useUi((s) => s.theme)
  return (
    <>
      <div className="box">
        <Row name={t('Language')}><List label={t('Language')} value={language()} options={LANGUAGES.map(([id, name]): [string, string] => [id, name])} onChange={(l) => { if (isLanguage(l)) shell.chooseLanguage(l) }} /></Row>
        <Row name={t('Theme')}><Segmented label={t('Theme')} value={theme} onChange={(v) => useUi.setState({ theme: v })} options={[{ value: 'dark', name: t('Dark') }, { value: 'light', name: t('Light') }, { value: 'system', name: t('System') }]} /></Row>
        <Row name={t('When the window is closed')}><span className="value">{t('Keeps running in the tray')}</span></Row>
        <SettingCount field="thumbnail_mb" name={t('Thumbnail cache (MB)')} step={100} min={20} max={20000} />
      </div>
      <div className="box"><Row name={t('Version')}><span className="value">{shell.version}</span></Row><Row name={t('Log')}><Button onClick={() => shell.showLog()}>{t('Show')}</Button></Row></div>
    </>
  )
}

const CONTENT: Record<SettingSection, () => ReactNode> = { comfy: Comfy, folders: Folders, generation: Generation, templates: Templates, backup: Backup, llm: Llm, view: View }

export function Settings() {
  const section = useUi((s) => s.settingSection)
  const Content = CONTENT[section]
  return (
    <div className="body settings">
      <nav aria-label={t('Setting groups')}>
        {SETTING_SECTIONS.map((b) => <button key={b.section} type="button" className={cx(b.section === section && 'selected')} aria-current={b.section === section ? 'page' : undefined} onClick={() => useUi.setState({ settingSection: b.section })}><i data-section={b.section}><b.icon size={14} strokeWidth={2} /></i>{b.name}</button>)}
      </nav>
      <main key={section}><h2>{SETTING_SECTIONS.find((b) => b.section === section)!.name}</h2><Content /></main>
    </div>
  )
}
