import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowRightLeft,
  Bell,
  CalendarDays,
  Check,
  ChevronDown,
  CircleDot,
  MapPin,
  Minus,
  Plus,
  Send,
  Trash2,
  X,
} from 'lucide-react'
import { request, tg, type Directory, type Journey, type Subscription, type Trip } from './api'

export function dayLabel(
  day: string,
  opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'long' },
) {
  return new Date(day).toLocaleDateString('ru-RU', { ...opts, timeZone: 'UTC' })
}

function shift(day: string, offset: number) {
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

function City({
  title,
  value,
  options,
  change,
  children,
}: {
  title: string
  value: string
  options: string[]
  change: (v: string) => void
  children: ReactNode
}) {
  return (
    <label className="city">
      {children}
      <span>
        <small>{title}</small>
        <strong>{value}</strong>
      </span>
      <ChevronDown size={16} />
      <select aria-label={title} value={value} onChange={(e) => change(e.target.value)}>
        {options.map((city) => (
          <option key={city}>{city}</option>
        ))}
      </select>
    </label>
  )
}

export function SearchPanel({
  directory,
  journey,
  change,
}: {
  directory: Directory
  journey: Journey
  change: (j: Journey) => void
}) {
  const { routes, today, last_day } = directory
  const { departure, destination, date } = journey
  const cities = [...new Set(routes.map(([a]) => a))]
  const destinations = (city: string) => routes.filter(([a]) => a === city).map(([, b]) => b)
  const reverse = destinations(destination).includes(departure)
  const [start, setStart] = useState(today)
  return (
    <section className="panel" aria-label="Поиск рейсов">
      <div className="cities">
        <City
          title="Откуда"
          options={cities}
          value={departure}
          change={(city) => {
            const to = destinations(city)
            change({
              departure: city,
              destination: to.includes(destination) ? destination : to[0],
              date,
            })
          }}
        >
          <CircleDot />
        </City>
        <button
          className="swap"
          disabled={!reverse}
          aria-label="Поменять города местами"
          onClick={() => change({ departure: destination, destination: departure, date })}
        >
          <ArrowRightLeft />
        </button>
        <City
          title="Куда"
          options={destinations(departure)}
          value={destination}
          change={(city) => change({ ...journey, destination: city })}
        >
          <MapPin />
        </City>
      </div>
      <div className="dates">
        {Array.from({ length: 5 }, (_, i) => {
          const day = shift(start, i)
          const label =
            day === today
              ? 'Сегодня'
              : day === shift(today, 1)
                ? 'Завтра'
                : dayLabel(day, { weekday: 'short' })
          return (
            <button
              key={day}
              aria-pressed={day === date}
              onClick={() => change({ ...journey, date: day })}
            >
              <small>{label}</small>
              {dayLabel(day, { day: 'numeric', month: 'short' }).replace('.', '')}
            </button>
          )
        })}
        <label className="calendar">
          <CalendarDays />
          <input
            aria-label="Выбрать дату"
            type="date"
            min={today}
            max={last_day}
            value={date}
            onChange={(e) => {
              const day = e.target.value
              if (day < today || day > last_day) return
              setStart(
                day < shift(today, 5) ? today : day > shift(last_day, -4) ? shift(last_day, -4) : day,
              )
              change({ ...journey, date: day })
            }}
          />
        </label>
      </div>
    </section>
  )
}

export type Choice =
  | { kind: 'remove'; item: Subscription }
  | { kind: 'follow-date'; item: Journey }
  | { kind: 'trip'; item: Journey; trip: Trip; watching?: number }

export function Details({
  choice,
  close,
  refresh,
}: {
  choice: Choice
  close: () => void
  refresh: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [places, setPlaces] = useState(choice.kind === 'trip' ? (choice.watching ?? 1) : 1)
  const [message, setMessage] = useState('')
  const { item } = choice
  const trip = choice.kind === 'trip' ? choice.trip : null
  const remove = choice.kind === 'remove'
  const chat = trip && trip.free_places >= places
  const time = remove ? choice.item.time : trip?.time
  const label = remove
    ? 'Удалить подписку'
    : chat
      ? 'Отправить в чат'
      : choice.kind === 'trip' && choice.watching
        ? 'Обновить подписку'
        : 'Отслеживать'
  useEffect(() => {
    ref.current?.showModal()
  }, [])

  async function submit() {
    setBusy(true)
    setError('')
    try {
      const result = await (remove
        ? request<{ message: string }>(
            'subscriptions/' + choice.item.id + '?is_date=' + !choice.item.time,
            'DELETE',
          )
        : request<{ message: string }>(chat ? 'chat' : 'subscriptions', 'POST', {
            ...item,
            time: trip?.time ?? '',
            trip_id: trip?.id,
            places,
          }))
      setMessage(result.message)
      refresh()
    } catch (e) {
      setError((e as Error).message)
      refresh()
    } finally {
      setBusy(false)
    }
  }
  return (
    <dialog
      ref={ref}
      aria-labelledby="modal-heading"
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) close()
      }}
      onClick={(event) => {
        if (!busy && event.target === ref.current) close()
      }}
    >
      <div className="sheet">
        <button className="icon dismiss" disabled={busy} onClick={close} aria-label="Закрыть">
          <X />
        </button>
        <h2 id="modal-heading">
          {item.departure} → {item.destination}
        </h2>
        <div className="when">
          {dayLabel(item.date)} {time && ' · ' + time}
        </div>
        {message ? (
          <>
            <p className="success">
              <Check />
              {message}
            </p>
            <button className="action primary" onClick={() => (chat ? tg?.close() : close())}>
              {chat ? 'Вернуться в чат' : 'Готово'}
            </button>
          </>
        ) : (
          <>
            {trip && (
              <div className="counter">
                <div>
                  <strong>Пассажиры</strong>
                  <small>Свободно · {trip.free_places}</small>
                </div>
                <button
                  className="icon"
                  aria-label="Уменьшить"
                  disabled={busy || places === 1}
                  onClick={() => setPlaces(places - 1)}
                >
                  <Minus />
                </button>
                <b>{places}</b>
                <button
                  className="icon"
                  aria-label="Увеличить"
                  disabled={busy || places === 4}
                  onClick={() => setPlaces(places + 1)}
                >
                  <Plus />
                </button>
              </div>
            )}
            <p>
              {remove
                ? 'Перестать получать уведомления по этой подписке?'
                : chat
                  ? 'Бот пришлёт рейс в чат. Там можно выбрать места и оформить бронь.'
                  : trip
                    ? 'Бот напишет в чат, когда на это время появится достаточно мест.'
                    : 'Бот напишет в чат, когда откроется бронирование на эту дату.'}
            </p>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <button
              className={'action primary' + (remove ? ' danger' : '')}
              disabled={busy}
              onClick={submit}
            >
              {busy ? (
                'Подождите…'
              ) : (
                <>
                  {remove ? <Trash2 /> : chat ? <Send /> : <Bell />}
                  {label}
                </>
              )}
            </button>
          </>
        )}
      </div>
    </dialog>
  )
}
