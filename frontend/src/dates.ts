const minskHour = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/Minsk',
  hour: '2-digit',
  hourCycle: 'h23',
})

export function bannerAt(now: number) {
  const hour = Number(minskHour.format(now))
  const isDay = hour >= 6 && hour < 20
  const nextHour = isDay ? 20 : hour < 6 ? 6 : 24 + 6
  const hourMs = 3_600_000
  return {
    period: isDay ? 'day' : 'night',
    delay: (nextHour - hour) * hourMs - (now % hourMs),
  }
}

export function dayLabel(
  day: string,
  opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'long' },
) {
  return new Date(day).toLocaleDateString('ru-RU', { ...opts, timeZone: 'UTC' })
}

export function shift(day: string, offset: number) {
  return new Date(Date.parse(day) + offset * 86400000).toISOString().slice(0, 10)
}

export function seats(n: number) {
  if (n === 0) return 'Нет мест'
  const unit = n % 10
  return (
    n +
    ' ' +
    (n % 100 >= 11 && n % 100 <= 14
      ? 'мест'
      : unit === 1
        ? 'место'
        : unit >= 2 && unit <= 4
          ? 'места'
          : 'мест')
  )
}

export function travelTime(minutes: number) {
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return [hours && hours + ' ч', rest && rest + ' мин'].filter(Boolean).join(' ')
}

export function arrival(time: string, duration: number) {
  const [hours, minutes] = time.split(':').map(Number)
  const end = hours * 60 + minutes + duration
  const pad = (n: number) => String(n).padStart(2, '0')
  return pad(Math.floor(end / 60) % 24) + ':' + pad(end % 60) + (end >= 1440 ? ' +1' : '')
}

export function fare(price: number, places = 1) {
  const total = (Math.round(price * 100) * places) / 100
  return (
    total.toLocaleString('ru-RU', { minimumFractionDigits: Number.isInteger(total) ? 0 : 2 }) + ' BYN'
  )
}

export function countdown(day: string, time: string, now: number) {
  // Published departures use Minsk (UTC+3) regardless of the passenger's time zone.
  const start = Date.parse(day + 'T' + time + ':00+03:00')
  const minutes = Math.ceil((start - now) / 60000)
  if (!(minutes > 0)) return ''
  const days = Math.floor(minutes / 1440)
  return [days && days + ' д', travelTime(minutes % 1440)].filter(Boolean).join(' ')
}

export const periods = [
  ['Утро', '00:00', '11:59'],
  ['День', '12:00', '17:59'],
  ['Вечер', '18:00', '23:59'],
] as const
