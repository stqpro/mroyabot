import assert from 'node:assert/strict'
import test from 'node:test'
import { arrival, travelTime, countdown, fare, periods } from '../src/dates.ts'

test('arrival highlights the following day and duration omits zero units', () => {
  assert.equal(arrival('09:10', 180), '12:10')
  assert.equal(arrival('23:30', 30), '00:00 +1')
  assert.equal(arrival('23:50', 125), '01:55 +1')
  assert.equal(travelTime(30), '30 мин')
  assert.equal(travelTime(180), '3 ч')
  assert.equal(travelTime(85), '1 ч 25 мин')
})

test('countdown follows Minsk time across year boundary', () => {
  const departure = Date.parse('2026-12-31T21:15:00Z')
  const remaining = (ms) => countdown('2027-01-01', '00:15', departure - ms)
  assert.equal(remaining(86400000), '1 д')
  assert.equal(remaining(86760000), '1 д 6 мин')
  assert.equal(remaining(1), '1 мин')
  assert.equal(remaining(0), '')
  assert.equal(remaining(-1), '')
})

test('fares are calculated in kopecks per seat', () => {
  assert.equal(fare(30), '30 BYN')
  assert.equal(fare(0), '0 BYN')
  assert.equal(fare(10.1, 3), '30,30 BYN')
})

test('each departure minute belongs to exactly one shortcut', () => {
  for (let i = 0; i < 1440; i++) {
    const time = new Date(60000 * i).toISOString().slice(11, 16)
    const matching = periods.filter(([, a, b]) => a <= time && time <= b)
    assert.equal(matching.length, 1)
    assert.equal(matching[0][0], i < 720 ? 'Утро' : i < 1080 ? 'День' : 'Вечер')
  }
})
