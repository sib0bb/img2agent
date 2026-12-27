import { describe, expect, it } from 'vitest'
import { ThumbQueue } from '../../electron/scheme'
import { verticalNeighbor, findImage, dateName, dateRange } from '../../src/gallery/calc'
import { dateTime } from '../../src/shared/format'

const row = (first: number, ...ratios: number[]) => ({ first, ratios, size: 200 })

describe('gallery calculations', () => {
  it('months and last days follow the calendar', () => {
    expect(dateRange('')).toEqual({})
    expect(dateRange('2026-12')).toEqual({ after: new Date(2026, 11, 1).getTime() / 1000, before: new Date(2027, 0, 1).getTime() / 1000 })
    const now = new Date(2026, 0, 3, 15, 30)
    expect(dateRange('0', now)).toEqual({ after: new Date(2026, 0, 3).getTime() / 1000 })
    expect(dateRange('7', now)).toEqual({ after: new Date(2025, 11, 27).getTime() / 1000 })
    expect(dateName('2026-02')).toBe('February 2026')
  })
  it('up and down go to the image with the closest center', () => {
    const s = [row(0, 0.7, 0.7, 0.7), row(3, 1.5, 0.7), row(5, 0.7)]
    expect([verticalNeighbor(s, 0, 1), verticalNeighbor(s, 2, 1), verticalNeighbor(s, 4, -1), verticalNeighbor(s, 4, 1)]).toEqual([3, 4, 2, 5])
    expect([verticalNeighbor(s, 0, -1), verticalNeighbor(s, 5, 1), verticalNeighbor([], 0, 1)]).toEqual([undefined, undefined, undefined])
  })
  it('a favorited or moved image stays selected, images with the same name are not mixed up', () => {
    const l = (...a: string[]) => a.map((key) => ({ key, variant: 1 }))
    expect(findImage(l('A_1_FAV.png'), 'A_1_.png')?.key).toBe('A_1_FAV.png')
    expect(findImage(l('B_1_.png', 'old/A_1_.png'), 'A_1_.png')?.key).toBe('old/A_1_.png')
    expect(findImage(l('x/A_1_.png', 'y/A_1_.png'), 'A_1_.png')).toBeUndefined()
    expect(findImage(l('A_1_.png'), undefined)).toBeUndefined()
  })
  it('the date of an older image includes the year', () => {
    const now = new Date(2026, 5, 1).getTime()
    expect(dateTime(new Date(2025, 2, 3, 14, 20).getTime() / 1000, now).replace(/\s/g, ' ')).toBe('March 3, 2025 at 2:20 PM')
    expect(dateTime(new Date(2026, 2, 3, 14, 20).getTime() / 1000, now).replace(/\s/g, ' ')).toBe('March 3 at 2:20 PM')
  })
})


it('thumbnail queue: runs up to the limit, then takes the latest request, and an error frees its place', async () => {
  const order = new ThumbQueue(2)
  const starting: number[] = []
  const drop: (() => void)[] = []
  const jobs = [0, 1, 2, 3, 4].map((n) => order.sequential(() => { starting.push(n); return new Promise<number>((r, h) => drop.push(() => n === 1 ? h(new Error('x')) : r(n))) }).catch(() => -1))
  const empty = () => new Promise((r) => setTimeout(r))
  await empty()
  expect(starting).toEqual([0, 1])
  for (let i = 0; i < 5; i++) { drop[i](); await empty() }
  expect(starting).toEqual([0, 1, 4, 3, 2])
  expect(await Promise.all(jobs)).toEqual([0, -1, 2, 3, 4])
})
