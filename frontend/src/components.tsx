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
import {
  request,
  tg,
  type Directory,
  type Day,
  type Schedule,
  type Journey,
  type Subscription,
  type Trip,
  type TicketMode,
} from './api'

import { dayLabel, shift, seats, fare, arrival, travelTime } from './dates'
import { watchTime } from './range'
import { Account } from './account'
import { useData } from './shared'
import { Calendar, labels } from './calendar'
import { haptic, useBackButton, useClosingConfirmation } from './telegram'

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
  children,
  directory,
  schedule,
  journey,
  change,
}: {
  children: ReactNode
  directory: Directory
  schedule?: Schedule
  journey: Journey
  change: (j: Journey) => void
}) {
  const { routes, today, last_day } = directory
  const { departure, destination, date } = journey
  const cities = [...new Set(routes.map(([a]) => a))]
  const destinations = (city: string) => routes.filter(([a]) => a === city).map(([, b]) => b)
  const reverse = destinations(destination).includes(departure)
  const calendarStart = (day: string) =>
    day < shift(today, 5) ? today : day > shift(last_day, -4) ? shift(last_day, -4) : day
  const [calendar, setCalendar] = useState(false)
  const [first, setFirst] = useState(() => calendarStart(date))
  const start = date < first || date > shift(first, 4) ? calendarStart(date) : first
  const params = new URLSearchParams({ departure, destination, date: start, days: '5' })
  // Wait for the selected date to populate the shared calendar cache.
  const selectedStatus = schedule?.trips.some((t) => t.free_places > 0)
    ? 'available'
    : schedule?.trips.length
      ? 'full'
      : 'empty'
  const days = useData<Day[]>(
    schedule ? 'calendar?' + params : null,
    schedule ? Date.parse(schedule.updated_at) : 0,
    true,
  )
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
          const status =
            day === date && schedule
              ? selectedStatus
              : (days.data?.[i]?.status ?? (days.error ? 'unknown' : undefined))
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
              <span
                className="day-dot"
                data-status={status}
                role="img"
                aria-label={status ? labels[status] : 'Проверяем места'}
                title={status ? labels[status] : undefined}
              />
            </button>
          )
        })}
        <button className="calendar" aria-label="Выбрать дату" onClick={() => setCalendar(true)}>
          <CalendarDays />
        </button>
      </div>
      {calendar && (
        <Calendar
          directory={directory}
          journey={journey}
          close={() => setCalendar(false)}
          choose={(day) => {
            setFirst(calendarStart(day))
            change({ ...journey, date: day })
            setCalendar(false)
          }}
        />
      )}
      {children}
    </section>
  )
}

export type Choice =
  | { kind: 'remove'; item: Subscription }
  | { kind: 'follow-date'; item: Journey }
  | { kind: 'trip'; item: Journey; trip: Trip; watching?: number; minimum: number }

export function Details({
  choice,
  close,
  refresh,
  openTrips,
}: {
  choice: Choice
  close: () => void
  refresh: () => void
  openTrips: (m: TicketMode) => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [places, setPlaces] = useState(
    choice.kind === 'trip' ? Math.max(choice.watching ?? 1, choice.minimum) : 1,
  )
  const [completed, setCompleted] = useState(false)
  const [checkout, setCheckout] = useState(false)
  const [message, setMessage] = useState('')
  useBackButton(() => {
    if (busy) return
    if (checkout && !completed) setCheckout(false)
    else close()
  })
  useClosingConfirmation(checkout && !completed)
  const { item } = choice
  const trip = choice.kind === 'trip' ? choice.trip : null
  const remove = choice.kind === 'remove'
  const chat = trip && trip.free_places >= places
  const time = remove ? watchTime(choice.item) : trip?.time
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
      haptic('success')
      refresh()
    } catch (e) {
      haptic('error')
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
        {trip && !message && !checkout && (trip.price != null || trip.duration) && (
          <div className="route-meta">
            {trip.duration && (
              <small>
                Прибытие ≈ {arrival(trip.time, trip.duration)} · В пути {travelTime(trip.duration)}
              </small>
            )}
            {trip.price != null && (
              <small>
                {fare(trip.price)} за место{places > 1 ? ' · Всего ' + fare(trip.price, places) : ''}
              </small>
            )}
          </div>
        )}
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
        ) : checkout && trip ? (
          <div className="checkout stack">
            <Account needsName>
              <Checkout
                journey={item}
                trip={trip}
                places={places}
                finished={() => setCompleted(true)}
                busy={busy}
                setBusy={setBusy}
                refresh={refresh}
                openTrips={openTrips}
              />
            </Account>
            {!completed && (
              <button disabled={busy} className="link" onClick={() => setCheckout(false)}>
                К выбору мест
              </button>
            )}
          </div>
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
                  onClick={() => {
                    haptic()
                    setPlaces(places - 1)
                  }}
                >
                  <Minus />
                </button>
                <b>{places}</b>
                <button
                  className="icon"
                  aria-label="Увеличить"
                  disabled={busy || places === 4}
                  onClick={() => {
                    haptic()
                    setPlaces(places + 1)
                  }}
                >
                  <Plus />
                </button>
              </div>
            )}
            <p>
              {remove
                ? 'Перестать получать уведомления по этой подписке?'
                : chat
                  ? trip.vehicle || 'На следующем шаге выберите остановку посадки.'
                  : trip
                    ? 'Получите уведомление о свободных местах или подайте заявку в резерв у перевозчика.'
                    : 'Бот напишет в чат, когда откроется бронирование на эту дату.'}
            </p>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            {chat && (
              <button className="action primary" disabled={busy} onClick={() => setCheckout(true)}>
                Забронировать
              </button>
            )}
            <button
              className={chat ? 'link secondary' : 'action primary' + (remove ? ' danger' : '')}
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
            {trip && !chat && (
              <button className="link secondary" disabled={busy} onClick={() => setCheckout(true)}>
                Встать в резерв
              </button>
            )}
          </>
        )}
      </div>
    </dialog>
  )
}

type Preview = {
  price: number | null
  ref: string
  fio: string
  vehicle: string
  stations: { id: number; name: string }[]
}

function Checkout({
  journey,
  trip,
  places,
  finished,
  busy,
  setBusy,
  refresh,
  openTrips,
}: {
  journey: Journey
  trip: Trip
  places: number
  finished: () => void
  busy: boolean
  setBusy: (v: boolean) => void
  refresh: () => void
  openTrips: (m: TicketMode) => void
}) {
  const reserve = trip.free_places < places
  const mode = reserve ? 'reserve' : 'booking'
  const [preview, setPreview] = useState<Preview>()
  const [station, setStation] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  useEffect(() => {
    let active = true
    request<Preview>('orders/preview', 'POST', {
      ...journey,
      time: trip.time,
      trip_id: trip.id,
      places,
      mode,
    })
      .then((data) => {
        if (active) setPreview(data)
      })
      .catch((e) => {
        if (active) {
          setError(e.message)
          refresh()
        }
      })
    return () => {
      active = false
    }
  }, [journey, trip, places, mode])
  async function submit() {
    if (!preview || busy || (!reserve && !station)) return
    setBusy(true)
    try {
      const data = await request<{ message: string }>('orders/confirm', 'POST', {
        ref: preview.ref,
        station_id: reserve ? null : Number(station),
      })
      finished()
      setMessage(data.message)
      haptic('success')
    } catch (e) {
      haptic('error')
      setError((e as Error).message)
    } finally {
      setBusy(false)
      refresh()
    }
  }
  if (message || error)
    return (
      <>
        {error ? (
          <span className="error" role="alert">
            {error}
          </span>
        ) : (
          <div className="success">
            <Check />
            {message}
          </div>
        )}
        <button className="action primary" onClick={() => openTrips(mode)}>
          Мои поездки
        </button>
      </>
    )
  if (!preview) return <small role="status">Проверяем рейс…</small>
  const stationName = preview.stations.find((s) => String(s.id) === station)?.name
  return (
    <>
      <h3>{reserve ? 'Заявка в резерв' : 'Проверьте бронь'}</h3>
      <div className="summary">
        <strong>
          {preview.fio} · {seats(places)}
        </strong>
        {preview.price != null && <small>Стоимость · {fare(preview.price, places)}</small>}
        {preview.vehicle && <small>{preview.vehicle}</small>}
      </div>
      {reserve ? (
        <small>Заявка в резерв не гарантирует места. Проверяйте её статус в разделе «Поездки».</small>
      ) : (
        <label>
          Остановка посадки
          <select value={station} disabled={busy} onChange={(e) => setStation(e.target.value)}>
            <option value="" disabled>
              Выберите остановку
            </option>
            {preview.stations.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          {stationName && stationName.length > 24 && <small>{stationName}</small>}
        </label>
      )}
      <button className="action primary" disabled={busy || (!reserve && !station)} onClick={submit}>
        {busy ? 'Отправляем…' : reserve ? 'Подтвердить резерв' : 'Подтвердить бронь'}
      </button>
    </>
  )
}
