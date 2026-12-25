import { useState, useRef, useEffect } from 'react'
import { BellRing, Check, ChevronDown, Clock3, Pencil, X } from 'lucide-react'
import { request, type Journey, type Subscription } from './api'
import { dayLabel, periods, seats } from './dates'
import { haptic, useBackButton } from './telegram'

type Window = { from: string; to: string; minimum: number }

export function watchTime(item: Subscription) {
  if (!item.until) return item.time
  if (item.time === '00:00' && item.until === '23:59') return 'Весь день'
  return item.time + '–' + item.until
}

export function RangeButton({
  journey,
  filter,
  edit,
  refresh,
}: {
  journey: Journey
  filter?: Window
  edit?: Subscription
  refresh: () => void
}) {
  const [open, toggle] = useState(false)
  const initial = edit
    ? { from: edit.time, to: edit.until, minimum: edit.places }
    : { from: filter?.from || '00:00', to: filter?.to || '23:59', minimum: filter?.minimum || 1 }
  return (
    <>
      <button
        className={edit ? 'link' : 'range-button'}
        onClick={() => {
          haptic()
          toggle(true)
        }}
      >
        {edit ? (
          <>
            <Pencil /> Изменить время
          </>
        ) : (
          <>
            <BellRing /> Отслеживать по времени
          </>
        )}
      </button>
      {open && (
        <RangeEditor
          journey={journey}
          initial={initial}
          id={edit?.id}
          refresh={refresh}
          close={() => toggle(false)}
        />
      )}
    </>
  )
}

// Native time inputs can render AM/PM even when the page language is Russian.
const minutes = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'))
const hours = minutes.slice(0, 24)

function Time24({
  label,
  value,
  change,
}: {
  label: string
  value: string
  change: (value: string) => void
}) {
  const [hour, minute] = value.split(':')
  return (
    <fieldset className="range-time">
      <legend>{label}</legend>
      <div className="time-parts">
        <span>
          <select aria-label="Часы" value={hour} onChange={(e) => change(e.target.value + ':' + minute)}>
            {hours.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
          <ChevronDown aria-hidden="true" />
        </span>
        <span aria-hidden="true">:</span>
        <span>
          <select
            aria-label="Минуты"
            value={minute}
            onChange={(e) => change(hour + ':' + e.target.value)}
          >
            {minutes.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
          <ChevronDown aria-hidden="true" />
        </span>
      </div>
    </fieldset>
  )
}

function RangeEditor({
  journey,
  initial,
  id,
  refresh,
  close,
}: {
  journey: Journey
  initial: Window
  id?: string
  refresh: () => void
  close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [from, start] = useState(initial.from)
  const [to, end] = useState(initial.to)
  const [places, setPlaces] = useState(initial.minimum)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState('')
  useEffect(() => ref.current?.showModal(), [])
  useBackButton(() => {
    if (!busy) close()
  })
  async function save() {
    const { departure, destination, date } = journey
    const values = { time: from, until: to, places }
    setBusy(true)
    setError('')
    try {
      const result = await request<{ message: string }>(
        id ? 'subscriptions/' + id : 'subscriptions/range',
        id ? 'PATCH' : 'POST',
        id ? values : { departure, destination, date, ...values },
      )
      setDone(result.message)
      haptic('success')
      refresh()
    } catch (e) {
      setError((e as Error).message)
      haptic('error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <dialog
      ref={ref}
      aria-labelledby="range-heading"
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) close()
      }}
    >
      <div className="sheet stack range-editor">
        <button className="icon dismiss" disabled={busy} onClick={close} aria-label="Закрыть">
          <X />
        </button>
        <h2 id="range-heading">{id ? 'Изменить подписку' : 'Места по времени'}</h2>
        <div>
          <strong>
            {journey.departure} → {journey.destination}
          </strong>
          <small>{dayLabel(journey.date)} · Время минское</small>
        </div>
        {done ? (
          <>
            <div className="success">
              <Check />
              {done}
            </div>
            <button className="action primary" onClick={close}>
              Готово
            </button>
          </>
        ) : (
          <>
            <div className="modes">
              {([['Весь день', '00:00', '23:59'], ...periods] as const).map(([label, a, b]) => (
                <button
                  key={label}
                  aria-pressed={from === a && to === b}
                  onClick={() => {
                    start(a)
                    end(b)
                    haptic()
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="times">
              <Time24 label="Отправление с" value={from} change={start} />
              <Time24 label="До включительно" value={to} change={end} />
            </div>
            {from > to && <small className="error">Конец диапазона раньше начала.</small>}
            <label>
              Нужно мест
              <select value={places} onChange={(e) => setPlaces(Number(e.target.value))}>
                {[1, 2, 3, 4].map((n) => (
                  <option key={n} value={n}>
                    {seats(n)}
                  </option>
                ))}
              </select>
            </label>
            <div className="range-note">
              <Clock3 />
              <small>
                Объединим подходящие рейсы в одно сообщение.{' '}
                {id
                  ? 'После изменения условий проверим места заново.'
                  : 'Сообщим, когда появятся новые варианты.'}
              </small>
            </div>
            {error && (
              <small className="error" role="alert">
                {error}
              </small>
            )}
            <button
              className="action primary"
              disabled={busy || !from || !to || from > to}
              onClick={save}
            >
              <BellRing />
              {id ? 'Сохранить' : 'Отслеживать'}
            </button>
          </>
        )}
      </div>
    </dialog>
  )
}
