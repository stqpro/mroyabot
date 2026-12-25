import { useEffect, useState } from 'react'
import {
  CornerUpLeft,
  Ticket,
  ChevronRight,
  Clock3,
  Heart,
  RefreshCw,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import type { Route, SavedRoutes, Journey, NextTicket } from './api'
import { countdown, dayLabel, periods } from './dates'
import { useData } from './shared'

export function NextTrip({
  routes,
  revision,
  reverse,
  open,
}: {
  routes: Route[]
  revision: number
  reverse: (t: Journey) => void
  open: () => void
}) {
  const { data } = useData<{ ticket: NextTicket | null }>('tickets/next', revision, true)
  const ticket = data?.ticket
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!ticket) return
    const tick = () => setNow(Date.now())
    tick()
    const timer = setInterval(tick, 15000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [ticket])
  const remaining = ticket && countdown(ticket.date, ticket.time, now)
  if (!ticket || !remaining) return null
  const canReturn = routes.some(([a, b]) => a === ticket.destination && b === ticket.departure)
  return (
    <section className="next-trip" aria-label="Ближайшая поездка">
      <button className="next-info" onClick={open}>
        <i>
          <Ticket />
        </i>
        <span>
          <small>
            Ближайшая поездка · {dayLabel(ticket.date)} в {ticket.time}
          </small>
          <strong>
            {ticket.departure} → {ticket.destination}
          </strong>
          <small className="remaining">До отправления · {remaining}</small>
          {ticket.pickup && <small>Посадка · {ticket.pickup}</small>}
        </span>
        <ChevronRight />
      </button>
      {canReturn && (
        <button className="link" onClick={() => reverse(ticket)}>
          <CornerUpLeft />
          Найти обратный рейс
        </button>
      )}
    </section>
  )
}

export function Saved({
  saved,
  journey,
  choose,
  save,
  clear,
}: {
  saved: SavedRoutes
  journey: Journey
  choose: (route: Route) => void
  save: (route: Route, favorite: boolean) => void
  clear: () => void
}) {
  const [open, setOpen] = useState(false)
  const current: Route = [journey.departure, journey.destination]
  const favorite = saved.favorites.some(([a, b]) => a === current[0] && b === current[1])
  return (
    <>
      <div className="shortcuts">
        <button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <X /> : <Clock3 />}Мои маршруты
        </button>
        <button className="link" aria-pressed={favorite} onClick={() => save(current, !favorite)}>
          <Heart fill={favorite ? 'currentColor' : 'none'} />
          {favorite ? 'В избранном' : 'В избранное'}
        </button>
      </div>
      {open && (
        <section className="saved stack">
          <strong>Избранное</strong>
          {!saved.favorites.length && <small>Выберите маршрут и нажмите «В избранное».</small>}
          {saved.favorites.map((r) => (
            <div key={r.join('-')} className="line">
              <button
                className="link"
                onClick={() => {
                  choose(r)
                  setOpen(false)
                }}
              >
                {r.join(' → ')}
              </button>
              <button className="icon" aria-label="Убрать из избранного" onClick={() => save(r, false)}>
                <Heart fill="currentColor" />
              </button>
            </div>
          ))}
          <div className="line">
            <strong>Недавние</strong>
            {!!saved.recent.length && (
              <button className="link" onClick={clear}>
                Очистить
              </button>
            )}
          </div>
          {!saved.recent.length && <small>Здесь появятся последние шесть направлений.</small>}
          {saved.recent.map((r) => (
            <button
              key={r.join('-')}
              className="link"
              onClick={() => {
                choose(r)
                setOpen(false)
              }}
            >
              {r.join(' → ')}
            </button>
          ))}
        </section>
      )}
    </>
  )
}

export const defaults = { from: '', to: '', minimum: 0 }
export function Filters({
  filter,
  updated,
  change,
  refresh,
}: {
  updated?: string
  filter: typeof defaults
  change: (v: typeof defaults) => void
  refresh: () => void
}) {
  const [open, setOpen] = useState(false)
  const active = Number(!!(filter.from || filter.to)) + Number(!!filter.minimum)
  return (
    <>
      <div className="title">
        <div>
          <h2>Расписание</h2>
          <small>Время минское</small>
        </div>
        <button className="action" aria-expanded={open} onClick={() => setOpen(!open)}>
          <SlidersHorizontal />
          Фильтры {active || ''}
        </button>
        <button className="icon" aria-label="Обновить расписание" onClick={refresh}>
          <RefreshCw />
        </button>
      </div>
      <div className="schedule-tools">
        <div className="periods" aria-label="Время отправления">
          {periods.map(([name, from, to]) => {
            const selected = filter.from === from && filter.to === to
            return (
              <button
                key={name}
                aria-pressed={selected}
                onClick={() => change({ ...filter, from: selected ? '' : from, to: selected ? '' : to })}
              >
                {name}
              </button>
            )
          })}
        </div>
        {updated && (
          <small className="updated">
            Обновлено{' '}
            <time dateTime={updated}>
              {new Date(updated).toLocaleTimeString('ru-RU', { timeZone: 'Europe/Minsk' })}
            </time>
          </small>
        )}
      </div>
      {(open || !!active) && (
        <div className="filters stack">
          {open && (
            <>
              <div className="times">
                <label>
                  Отправление с
                  <input
                    type="time"
                    value={filter.from}
                    onChange={(e) => change({ ...filter, from: e.target.value })}
                  />
                </label>
                <label>
                  До включительно
                  <input
                    type="time"
                    value={filter.to}
                    onChange={(e) => change({ ...filter, to: e.target.value })}
                  />
                </label>
              </div>
              {filter.to && filter.to < filter.from && (
                <small className="error">Конец интервала раньше начала.</small>
              )}
              <small>Свободных мест</small>
              <div className="modes">
                {[0, 1, 2, 3, 4].map((n) => (
                  <button
                    key={n}
                    aria-pressed={filter.minimum === n}
                    onClick={() => change({ ...filter, minimum: n })}
                  >
                    {n ? n + '+' : 'Любое'}
                  </button>
                ))}
              </div>
            </>
          )}
          {!!active && (
            <div className="line">
              <small>
                {filter.from || '00:00'} – {filter.to || '23:59'}
                {filter.minimum ? ' · мест от ' + filter.minimum : ''}
              </small>
              <button className="link" onClick={() => change(defaults)}>
                Сбросить
              </button>
            </div>
          )}
        </div>
      )}
    </>
  )
}
