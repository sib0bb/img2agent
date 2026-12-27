import { describe, expect, it } from 'vitest'
import { JobWatcher, jobNotification } from '../../electron/notifications'
import { ThumbCache } from '../../electron/scheme'
import type { JobDetail, JobSummary, Character } from '../../src/api/types'
import { tilesLayout } from '../../src/image/ThumbGrid'
import { columnWidth } from '../../src/image/ResultGrid'
import { visibleStrip, stripWidth, stripLayout } from '../../src/image/strip'
import { actualScale, realScale, scrollTo, FIT, fit, hold, zoomTo } from '../../src/image/zoom'
import { fileName, matches, daysAgo, when, durationText } from '../../src/shared/format'
import { shortDiff } from '../../src/shared/diffs'
import { visibleRange, visibleScroll, at, offsets } from '../../src/shared/virtual'
import { findPart, writeTag } from '../../src/shared/tagPart'
import { searchCharacter } from '../../src/shared/characterSearch'

const job = (p: Partial<JobSummary> = {}): JobSummary => ({
  id: 'a', kind: 'generation', title: 'Alice', source: 'user', status: 'running', held: false, created: 1, started: 1, finished: null, total: 4, completed: 0,
  failed: 0, missing: 0, seconds_left: null, message: '', grid: '', first_prompt: '', first_image: '', ...p,
})

describe('zoom', () => {
  const box = { w: 1000, h: 800 }
  const vertical = { w: 832, h: 1216 }
  /** Where a point, measured from the box center, falls on the fitted image. */
  const underneath = (z: typeof FIT, n: { x: number; y: number }, g = vertical) => {
    const s = fit(box, g)
    const o = realScale(z, box, g, 1)
    return [(n.x - z.x * g.w * s) / o, (n.y - z.y * g.h * s) / o]
  }
  it('the point under the cursor stays in place', () => {
    const cursor = { x: 60, y: -150 }
    const before = underneath(FIT, cursor)
    const z = zoomTo(FIT, 4, cursor, box, vertical, 1)
    underneath(z, cursor).forEach((v, i) => expect(v).toBeCloseTo(before[i], 3))
    const more = zoomTo(z, 6, cursor, box, vertical, 1)
    underneath(more, cursor).forEach((v, i) => expect(v).toBeCloseTo(before[i], 3))
  })
  it('1:1 takes display scaling into account', () => {
    expect(actualScale(box, vertical, 1.5) * fit(box, vertical) * 1.5).toBeCloseTo(1)
    expect(zoomTo(FIT, actualScale(box, vertical, 1), { x: 0, y: 0 }, box, vertical, 1, true).one).toBe(true)
  })
  it('zooming out returns to fit and leaves no gap at the edge', () => {
    expect(zoomTo({ scale: 1.1, x: 0, y: 0 }, 0.9, { x: 0, y: 0 }, box, vertical, 1)).toBe(FIT)
    const z = scrollTo({ scale: 3, x: 0, y: 0 }, { x: 1e5, y: 1e5 }, box, vertical, 1)
    const s = fit(box, vertical)
    expect(z.x * vertical.w * s + box.w / 2).toBeCloseTo((vertical.w * s * 3) / 2)
  })
  it('the same area holds for an image of another size', () => {
    const z = zoomTo(FIT, 5, { x: 100, y: 100 }, box, vertical, 1)
    const horizontal = hold(z, box, { w: 1216, h: 832 }, 1)
    expect([horizontal.scale, horizontal.x, horizontal.y]).toEqual([z.scale, z.x, z.y])
  })
})

describe('virtual list', () => {
  const o = offsets([28, 34, 34, 28, 34])
  it('finds the position and the range', () => {
    expect([0, 27, 28, 95, 96, 999].map((k) => at(o, k))).toEqual([0, 0, 1, 2, 3, 4])
    expect(visibleRange(o, 30, 40, 0)).toEqual([1, 3])
    expect(visibleRange([0], 0, 100)).toEqual([0, 0])
    const [a, b] = visibleRange(offsets(Array(5000).fill(34)), 80_000, 800)
    expect(b - a).toBeLessThan(40)
  })
  it('does not leave a row under the sticky header', () => {
    expect(visibleScroll(o, 1, 60, 50, 20)).toBe(8)
    expect(visibleScroll(o, 4, 0, 60)).toBe(98)
    expect(visibleScroll(o, 2, 40, 100)).toBe(40)
  })
})

describe('strip', () => {
  const item = (no: number, status: 'finished' | 'waiting' | 'error', w = 832, h = 1216) => ({ no, status, image: status === 'finished' ? `A_${no}.png` : '', width: w, height: h, variant_id: 's', character: 'A', prompt: 'p', final_prompt: 'p', seed: 1, label: '', cell: null, input: '', duration: 1, cache: false, error: '' })
  const a = { ...job({ status: 'stopped', total: 4, completed: 2, missing: 2 }), contact: [], items: [item(1, 'finished'), item(2, 'finished', 1216, 832), item(3, 'error'), item(4, 'waiting')] } as JobDetail
  it('keeps the ratio and shows missing images only in a running job', () => {
    const [d] = stripLayout([a], { a }, 76)
    expect(d.items.map((o) => o.w)).toEqual([52, 111])
    expect(d.missing).toBe(2)
    const [s] = stripLayout([job()], { a: { ...a, status: 'running' } }, 76)
    expect(s.items).toHaveLength(3)
    expect(s.missing).toBe(0)
  })
  it('returns only the visible images of a large job', () => {
    const y = stripLayout([job({ total: 900, completed: 900, status: 'finished' })], {}, 76)
    expect(stripWidth(y)).toBeGreaterThan(50_000)
    expect(visibleStrip(y, 10_000, 11_000)[0].items.length).toBeLessThan(25)
  })
})

it('grid columns fit the window', () => {
  for (const [w, n] of [[1024, 3], [1440, 4], [1440, 12], [500, 8]]) expect(150 + 47 + n * (columnWidth(w, 150, n, 330) + 8)).toBeLessThanOrEqual(w)
  expect(columnWidth(2560, 150, 2, 330)).toBe(330)
  expect(columnWidth(0, 150, 2, 330)).toBe(0)
})

describe('tiles', () => {
  it('fills the rows and does not enlarge the last one', () => {
    const y = tilesLayout([0.7, 0.7, 1.5, 0.7, 0.7, 0.7, 0.7], 900, 220, 6)
    expect(y.flatMap((s) => s.ratios)).toHaveLength(7)
    for (const s of y.slice(0, -1)) expect(s.ratios.reduce((t, o) => t + o * s.size, 6 * (s.ratios.length - 1))).toBeGreaterThan(880)
    expect(y.at(-1)!.size).toBeLessThanOrEqual(220)
  })
})

describe('tag completion', () => {
  const p = (text: string) => { const i = text.indexOf('¦'); return findPart(text.replace('¦', ''), i) }
  const select = (text: string, tag: string) => {
    const plain = text.replace('¦', '')
    const part = p(text)!
    const y = writeTag(plain, part, tag)
    return plain.slice(0, part.press) + y.text + plain.slice(y.last)
  }
  it('finds the part being typed', () => {
    expect(p('smile, thig¦')).toEqual({ press: 7, last: 11, text: 'thig' })
    expect(p('(long ha¦, x')?.text).toBe('long ha')
    expect(p('a\nred ey¦')?.text).toBe('red ey')
    expect(p('blue e¦yes, x')).toMatchObject({ press: 0, last: 9 })
  })
  it('suggests nothing in sentences, weights, comments and the seed part', () => {
    for (const m of ['s¦', 'she is walking slowly¦', '# not al¦', 'park ||| 10¦', '(smile:1.2)¦', 'smile:¦']) expect(p(m), m).toBeUndefined()
  })
  it('adds a comma only when needed', () => {
    expect(select('a, thig¦', 'thighhighs')).toBe('a, thighhighs, ')
    expect(select('thig¦, b', 'thighhighs')).toBe('thighhighs, b')
  })
  it('does not delete the text on the right', () => {
    expect(select('sitt¦ standing, she waves', 'sitting')).toBe('sitting, standing, she waves')
    expect(select('sitt¦standing, x', 'sitting')).toBe('sitting, x')
    expect(select('a, sitt¦\nb', 'sitting')).toBe('a, sitting, \nb')
    expect(select('(sitt¦ on bed:1.2), x', 'sitting')).toBe('(sitting, on bed:1.2), x')
    expect(select('look¦ at viewer, x', 'looking at viewer')).toBe('looking at viewer, x')
    expect(select('blue e¦yes smile', 'blue eyes')).toBe('blue eyes, smile')
  })
})

describe('format', () => {
  const now = new Date(2026, 11, 22, 12).getTime()
  const before = (time: number) => now / 1000 - time * 3600
  it('time', () => {
    expect([0, 13, 40, 24 * 20, 24 * 90].map((s) => daysAgo(before(s), now))).toEqual(['Today', 'Yesterday', '2 days ago', '3 weeks ago', '3 months ago'])
    expect([0, 0.5, 3, 8].map((s) => when(before(s), now))).toEqual(['Just now', '30 min ago', '3 hr ago', 'Today'])
    expect([null, 0.2, 59, 600, 5400].map(durationText)).toEqual(['', '1 sec', '59 sec', '10 min', '1 hr 30 min'])
  })
  it('search ignores case and accents', () => {
    expect(matches('zoe', 'Zoë')).toBe(true)
    expect(matches('ali light', 'Alice', 'Lighthouse')).toBe(true)
    expect(matches('ali night', 'Alice', 'Lighthouse')).toBe(false)
    expect(matches('アリス', 'アリス・リデル')).toBe(true)
    expect(matches('小红', '小红帽')).toBe(true)
    const k = (name: string, series = '') => ({ name, series, variants: [] }) as unknown as Character
    expect(searchCharacter([k('Mina Al'), k('Alice')], 'al').map((x) => x.name)).toEqual(['Alice', 'Mina Al'])
  })
  it('file name and short diff', () => {
    expect(fileName('Series\\Sub\\girl.safetensors')).toEqual({ name: 'girl', folder: 'Series › Sub' })
    const long = 'a, '.repeat(40)
    const [e, y] = shortDiff(`${long}red hair, ${long}`, `${long}blue hair, ${long}`)
    expect(e).toContain('red')
    expect(y).toContain('blue')
    expect(y.length).toBeLessThan(80)
  })
})

describe('notification and taskbar', () => {
  it('is silent about a job the user stopped', () => {
    expect(jobNotification('running', job({ status: 'finished', completed: 4 }))?.text).toBe('4 images ready')
    expect(jobNotification('running', job({ status: 'stopped', completed: 1 }))).toBeUndefined()
    expect(jobNotification('running', job({ status: 'stopped', failed: 5, message: '5 errors in a row' }))?.text).toBe('5 errors in a row')
    expect(jobNotification('finished', job({ status: 'finished' }))).toBeUndefined()
    expect(jobNotification(undefined, job({ status: 'awaiting_approval', source: 'llm:Claude' }))?.title).toBe('Claude is waiting for your approval')
  })
  it('sends progress at most once a second, and the end at once', () => {
    const incoming: number[] = []
    const z = new JobWatcher(() => undefined, (o) => incoming.push(o))
    z.event({ kind: 'job', data: job() })
    for (let i = 1; i <= 20; i++) z.event({ kind: 'progress', data: { job_id: 'a', no: 1, value: i, max: 20, node: '' } })
    z.event({ kind: 'job', data: job({ status: 'finished' }) })
    expect(incoming).toEqual([0, -1])
  })
})

it('the thumbnail cache drops the least recently used one over its limit', () => {
  const b = new ThumbCache(800)
  for (const k of ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']) b.put(k, new ArrayBuffer(100), 'x')
  b.take('a')
  b.put('i', new ArrayBuffer(100), 'x')
  expect([!!b.take('a'), !!b.take('b'), !!b.take('i')]).toEqual([true, false, true])
})
