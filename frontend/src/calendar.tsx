import { useEffect, useRef, useState } from 'react'
import { CalendarDays, ChevronLeft, ChevronRight, X } from 'lucide-react'
import type { Directory, Journey } from './api'
import { dayLabel, shift } from './dates'
import { useData } from './shared'
import { useBackButton, haptic } from './telegram'

type Day = { date: string; status: 'available' | 'full' | 'empty' | 'unknown'; max_places?: number }
const labels = { available: 'Есть места', full: 'Нет мест', empty: 'Нет рейсов', unknown: 'Нет данных' }

export function Calendar({
  directory,
  journey,
  choose,
  close,
}: {
  directory: Directory
  journey: Journey
  choose: (day: string) => void
  close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { today, last_day: last } = directory
  const [offset, setOffset] = useState(
    () => Math.floor((Date.parse(journey.date) - Date.parse(today)) / (7 * 86400000)) * 7,
  )
  const start = shift(today, offset)
  const days = Array.from({ length: 7 }, (_, i) => shift(start, i)).filter((day) => day <= last)
  const { data, error } = useData<Day[]>('calendar?' + new URLSearchParams({ ...journey, date: start }))
  useBackButton(close)
  useEffect(() => {
    dialog.current?.showModal()
  }, [])
  function move(delta: number) {
    haptic()
    setOffset(offset + delta)
  }
  return (
    <dialog
      ref={dialog}
      aria-labelledby="calendar-title"
      onCancel={close}
      onClick={(e) => {
        if (e.target === dialog.current) close()
      }}
    >
      <div className="sheet">
        <button className="icon dismiss" aria-label="Закрыть календарь" onClick={close}>
          <X />
        </button>
        <h2 id="calendar-title">Дата поездки</h2>
        <small>
          {journey.departure} → {journey.destination}
        </small>
        <div className="line week-heading">
          <button
            className="icon"
            aria-label="Предыдущая неделя"
            disabled={!offset}
            onClick={() => move(-7)}
          >
            <ChevronLeft />
          </button>
          <strong>
            {dayLabel(start)} – {dayLabel(days[days.length - 1])}
          </strong>
          <button
            className="icon"
            aria-label="Следующая неделя"
            disabled={shift(start, 7) > last}
            onClick={() => move(7)}
          >
            <ChevronRight />
          </button>
        </div>
        <div className="week">
          {days.map((day, index) => {
            const item = data?.[index]
            const label =
              day === today
                ? 'Сегодня'
                : day === shift(today, 1)
                  ? 'Завтра'
                  : dayLabel(day, { weekday: 'short' })
            return (
              <button key={day} aria-pressed={day === journey.date} onClick={() => choose(day)}>
                <span>
                  {label} · {dayLabel(day)}
                </span>
                {item ? (
                  <span className="availability" data-status={item.status}>
                    {labels[item.status]}
                  </span>
                ) : error ? (
                  <small>Нет данных</small>
                ) : (
                  <span className="shimmer" aria-label="Проверяем места" />
                )}
              </button>
            )
          })}
        </div>
        {error && <small role="alert">{error}</small>}
        <div className="line week-footer">
          <button className="link" onClick={() => choose(today)}>
            Сегодня
          </button>
          <label className="date-jump link">
            <CalendarDays />К дате
            <input
              aria-label="Перейти к дате"
              type="date"
              min={today}
              max={last}
              value={journey.date}
              onChange={(e) => {
                const day = e.target.value
                if (day >= today && day <= last) choose(day)
              }}
            />
          </label>
        </div>
      </div>
    </dialog>
  )
}
