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
