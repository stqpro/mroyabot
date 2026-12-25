import assert from 'node:assert/strict'
import test from 'node:test'
import { bannerAt } from '../src/dates.ts'

test('Minsk banner switches at 06:00 and 20:00 independently of device time', () => {
  for (const [time, period, delay] of [
    ['2026-01-01T02:59:59.999Z', 'night', 1],
    ['2026-01-01T03:00:00Z', 'day', 14 * 3600000],
    ['2026-07-01T16:59:59.999Z', 'day', 1],
    ['2026-07-01T17:00:00Z', 'night', 10 * 3600000],
    ['2026-12-31T21:00:00Z', 'night', 6 * 3600000],
  ]) {
    assert.deepEqual(bannerAt(Date.parse(time)), { period, delay }, time)
  }
})
