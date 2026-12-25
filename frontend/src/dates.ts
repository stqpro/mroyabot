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
