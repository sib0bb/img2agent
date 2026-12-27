// Test prompts: a separate list per model family, with fixed seeds. Used as grid rows and in the epoch test's Flexibility group.
import { useRef, useState, type DragEvent } from 'react'
import { ArrowDown, ArrowUp, Check, Pencil, Plus, Trash2, Undo2 } from 'lucide-react'
import { api } from '../api/client'
import type { TestPrompt } from '../api/types'
import { notify, attempt } from '../state/notification'
import { t, tn } from '../i18n'
import { cx } from '../shared/format'
import { PRESET_SIZES } from '../shared/resolution'
import { Button, List, Row, NumberField, Segmented } from '../shared/Controls'
import { useInstantText } from '../shared/hooks'
import { RecordStatus } from '../shared/CharacterField'
import { Window, openMenu } from '../shared/Layer'
import { PromptField } from '../shared/PromptField'
import { readTestPrompts, writeTestPrompts, useLab } from './state'

export type Family = 'anima' | 'sdxl'
const MAX_SEEDS = 2 ** 32 - 1

const current = () => useLab.getState().testPrompts ?? []
const change = (id: number, p: Partial<TestPrompt>, rethrow = false) => writeTestPrompts(current().map((x) => x.id === id ? { ...x, ...p } : x), rethrow)

export const shortName = (prompt: string) => prompt.split(',').slice(0, 2).join(',').trim().slice(0, 28) || t('New prompt')

/** Appends the prompts and returns their ids. */
export async function addTestPrompt(fresh: TestPrompt[]): Promise<number[]> {
  if (!useLab.getState().testPrompts) await readTestPrompts()
  const before = new Set(current().map((p) => p.id))
  const l = await writeTestPrompts([...current(), ...fresh])
  return (l ?? []).map((p) => p.id!).filter((id) => !before.has(id))
}

/** From ComfyUI PNGs: the prompt without the character's base, the seed and the size. */
async function addFromImages(files: File[]): Promise<number[]> {
  const fresh: TestPrompt[] = []
  for (const f of files) {
    const t = await attempt(async () => api('POST /draft', { query: { name: f.name }, body: await f.arrayBuffer() }))
    const prompt = t && (t.prompt.trim() || t.full_prompt.trim())
    if (prompt) fresh.push({ name: shortName(prompt), prompt, seed: t.seed, size: t.size, family: t.family === 'sdxl' ? 'sdxl' : 'anima' })
  }
  if (!fresh.length) return []
  const ids = await addTestPrompt(fresh)
  if (ids.length) notify(tn(ids.length, '{n} test prompt added', '{n} test prompts added'))
  return ids
}

function Editor({ p }: { p: TestPrompt }) {
  const id = p.id!
  const name = useInstantText(`test-name:${id}`, p.name ?? '', (t) => change(id, { name: t }, true), { singleRow: t('Test prompt name') })
  // An empty prompt is not saved; the text stays in the field.
  const prompt = useInstantText(`test-prompt:${id}`, p.prompt, async (t) => { if (t.trim()) await change(id, { prompt: t }, true) })
  const size = p.size ? p.size.join('x') : ''
  return (
    <div className="tp-order">
      <input className="field" aria-label={t('Name')} value={name.text} onChange={(e) => name.write(e.target.value)} onBlur={() => void name.process()} />
      <PromptField className="field" row={4} aria-label={t('Prompt')} value={prompt.text} onChange={prompt.write} onBlur={() => void prompt.process()} /><RecordStatus a={prompt} />
      <Row name={t('Seed')}><NumberField wide label={t('Seed')} max={MAX_SEEDS} value={p.seed} onChange={(v) => v !== undefined && void change(id, { seed: Math.round(v) })} /></Row>
      <Row name={t('Size')}><List label={t('Size')} value={size} onChange={(v) => void change(id, { size: v ? v.split('x').map(Number) : null })}
        options={[['', t('Same as the character')], ...(size && !PRESET_SIZES.some((b) => `${b.w}x${b.h}` === size) ? [[size, size.replace('x', '×')] as [string, string]] : []), ...PRESET_SIZES.map((b): [string, string] => [`${b.w}x${b.h}`, `${b.w}×${b.h}, ${b.name}`])]} /></Row>
    </div>
  )
}

export function TestPromptList({ family, selected, onSelect }: { family: Family; /** When given, each row has a checkbox */ selected?: number[]; onSelect?: (ids: number[]) => void }) {
  const all = useLab((s) => s.testPrompts) ?? []
  const [open, setOpen] = useState<number>()
  const [dragged, setDragged] = useState<number>()
  const [over, setOver] = useState(false)
  const file = useRef<HTMLInputElement>(null)
  const list = all.filter((p) => p.family === family)
  const added = (ids: number[]) => { if (ids.length) onSelect?.([...(selected ?? []), ...ids]) }
  /** The place is within the family's own list; prompts of the other family do not move. */
  function move(id: number, place: number) {
    const order = list.filter((p) => p.id !== id)
    order.splice(Math.max(0, Math.min(order.length, place)), 0, list.find((p) => p.id === id)!)
    void writeTestPrompts(all.map((p) => p.family === family ? order.shift()! : p))
  }
  async function fresh() {
    const ids = await addTestPrompt([{ name: t('New prompt'), prompt: 'portrait', family }])
    added(ids)
    setOpen(ids[0])
  }
  async function remove(p: TestPrompt) {
    const before = current()
    if (!await writeTestPrompts(before.filter((x) => x.id !== p.id))) return
    onSelect?.((selected ?? []).filter((x) => x !== p.id))
    notify(t('{name} deleted', { name: p.name ?? '' }), { action: { name: t('Undo'), run: () => void writeTestPrompts(before).then(() => { if (selected?.includes(p.id!)) onSelect?.(selected) }) } })
  }
  async function drop(e: DragEvent) {
    setOver(false)
    const png = [...e.dataTransfer.files].filter((f) => /\.png$/i.test(f.name))
    if (!e.dataTransfer.files.length) return
    e.preventDefault()
    if (!png.length) { notify(t('Only PNG images generated by ComfyUI can be dropped here.'), { error: true }); return }
    added(await addFromImages(png))
  }
  return (
    <div className={cx('test-prompts', over && 'over')} onDrop={(e) => void drop(e)} onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false) }}
      onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); setOver(true) } }}>
      {list.map((p, i) => {
        const id = p.id!
        const marked = selected?.includes(id)
        const toggle = () => onSelect ? onSelect(marked ? selected!.filter((x) => x !== id) : [...selected!, id]) : setOpen(open === id ? undefined : id)
        return (
          <div key={id} className={cx('tp', marked && 'selected', dragged === id && 'dragged')} onDragOver={(e) => { if (dragged !== undefined) e.preventDefault() }} onDrop={() => { if (dragged !== undefined) move(dragged, i); setDragged(undefined) }}>
            <div draggable={open !== id} onDragStart={() => setDragged(id)} onDragEnd={() => setDragged(undefined)}
              onKeyDown={(e) => { const direction = { ArrowUp: -1, ArrowDown: 1 }[e.key]; if (e.altKey && direction) { e.preventDefault(); move(id, i + direction) } }}>
              {onSelect && <button type="button" role="checkbox" aria-checked={marked} aria-label={p.name} className="mark-box" onClick={toggle}>{marked && <Check size={12} strokeWidth={3} />}</button>}
              <button type="button" className="tp-name" tabIndex={onSelect ? -1 : 0} title={p.prompt} onClick={toggle}><b>{p.name}</b><small>{t('Seed {seed}', { seed: p.seed ?? '' })}{p.size && `, ${p.size.join('×')}`}</small></button>
              <Button icon={Pencil} hint={t('Edit')} name={t('Edit {name}', { name: p.name ?? '' })} active={open === id} onClick={() => setOpen(open === id ? undefined : id)} />
            </div>
            {open === id && (
              <><Editor p={p} />
                <div className="tp-actions"><Button icon={ArrowUp} hint={t('Move up')} shortcut="Alt ↑" disabled={!i} onClick={() => move(id, i - 1)} /><Button icon={ArrowDown} hint={t('Move down')} shortcut="Alt ↓" disabled={i === list.length - 1} onClick={() => move(id, i + 1)} /><span className="spacer" /><Button icon={Trash2} hint={t('Delete')} name={t('Delete {name}', { name: p.name ?? '' })} onClick={() => void remove(p)} /></div></>
            )}
          </div>
        )
      })}
      {!list.length && <small>{t('No test prompts for this model family')}</small>}
      <div className="side-by-side">
        <Button kind="plain" icon={Plus} onClick={(e) => openMenu(e, [
          { name: t('New prompt'), icon: Plus, run: () => void fresh() }, { name: t('Add from PNG (or drop files here)'), run: () => file.current?.click() }, '-',
          { name: t('Restore the previous list'), icon: Undo2, run: () => void attempt(() => api('POST /test-prompts/previous')).then((l) => { if (l) useLab.setState({ testPrompts: l }) }) },
        ])}>{t('Add prompt')}</Button>
        <input ref={file} type="file" hidden multiple accept=".png" aria-label={t('Choose PNG files')} onChange={(e) => { const l = [...e.target.files ?? []]; e.target.value = ''; void addFromImages(l).then(added) }} />
      </div>
    </div>
  )
}

export function TestPromptWindow({ family: first, onClose }: { family: Family; onClose: () => void }) {
  const [family, setFamily] = useState(first)
  return (
    <Window name={t('Test prompts')} onClose={onClose} width={460} className="test-window">
      <header className="side-by-side"><h2>{t('Test prompts')}</h2><span className="spacer" /><Segmented small label={t('Model family')} value={family} onChange={setFamily} options={[{ value: 'anima', name: 'Anima' }, { value: 'sdxl', name: 'SDXL' }]} /></header>
      <TestPromptList family={family} /><footer><Button kind="main" onClick={onClose}>{t('Done')}</Button></footer>
    </Window>
  )
}
