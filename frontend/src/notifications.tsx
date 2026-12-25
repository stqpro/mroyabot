import { useState } from 'react'
import { BellRing, CalendarDays, ChevronRight, Pause, Play, Trash2 } from 'lucide-react'
import { request, type Subscription } from './api'
import { dayLabel, seats } from './dates'
import { Status, useData } from './shared'
import { haptic } from './telegram'

const groups = [
  [
    'Подписки',
    [
      ['seats', 'Свободные места'],
      ['dates', 'Открытие продаж'],
    ],
  ],
  [
    'До отправления',
    [
      ['before_1440', 'За сутки'],
      ['before_180', 'За 3 часа'],
      ['before_60', 'За час'],
      ['before_30', 'За 30 минут'],
    ],
  ],
  [
    'Изменения поездки',
    [
      ['confirmation', 'Подтверждение брони или резерва'],
      ['cancellation', 'Отмена поездки'],
      ['reschedule', 'Перенос отправления'],
      ['vehicle', 'Назначение или смена автомобиля'],
      ['driver', 'Смена водителя'],
    ],
  ],
] as const

type Settings = Record<string, boolean>

export function Preferences({ changed }: { changed: () => void }) {
  const [revision, reload] = useState(0)
  const { data, error } = useData<Settings>('preferences', revision)
  const [saved, setSaved] = useState<Settings>()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const settings = saved ?? data
  async function toggle(key: string, value: boolean) {
    setBusy(true)
    setProblem('')
    try {
      setSaved(await request<Settings>('preferences', 'PATCH', { [key]: value }))
      if (key === 'dates' || key === 'seats') changed()
      haptic()
    } catch (e) {
      setProblem((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="preferences" aria-label="Настройки уведомлений">
      <h2>
        <BellRing /> Уведомления
      </h2>
      <small>Настройки сохраняются автоматически. Отключённые подписки остаются в списке.</small>
      {problem && (
        <p role="alert" className="error">
          {problem}
        </p>
      )}
      {!settings ? (
        <Status error={error} retry={() => reload(revision + 1)} />
      ) : (
        groups.map(([name, options]) => (
          <fieldset key={name}>
            <legend>{name}</legend>
            {options.map(([key, label]) => (
              <button
                type="button"
                role="switch"
                aria-checked={settings[key]}
                key={key}
                disabled={busy}
                onClick={() => toggle(key, !settings[key])}
              >
                {label}
                <span />
              </button>
            ))}
          </fieldset>
        ))
      )}
      <small>
        После окончания сессии напоминания приходят по сохранённым данным. Чтобы проверить изменения,
        войдите снова. Выход из профиля удаляет напоминания.
      </small>
    </section>
  )
}

function WatchCard({
  item,
  refresh,
  remove,
  visit,
  profile,
}: {
  item: Subscription
  refresh: () => void
  remove: () => void
  visit: () => void
  profile: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function edit(patch: { places?: number; paused?: boolean }) {
    setBusy(true)
    setError('')
    try {
      await request('subscriptions/' + item.id, 'PATCH', patch)
      refresh()
      haptic()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const last = item.checked_at
    ? new Date(item.checked_at * 1000).toLocaleString('ru-RU', {
        timeZone: 'Europe/Minsk',
        day: 'numeric',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
      })
    : ''
  return (
    <article className="watch-card">
      <div className="line">
        <button className="watch-route" onClick={visit}>
          {item.departure} → {item.destination}
          <ChevronRight />
        </button>
        <button className="icon" aria-label="Удалить подписку" disabled={busy} onClick={remove}>
          <Trash2 />
        </button>
      </div>
      <div className="watch-date">
        {dayLabel(item.date)}
        {item.time && ' · ' + item.time}
      </div>
      <small>
        {(item.paused || item.muted) && 'На паузе · '}
        {last ? 'Проверено ' + last + ' · ' : !item.paused && !item.muted && 'Ожидает проверки · '}
        Интервал {item.interval} мин
      </small>
      <div className="watch-actions">
        {item.time && (
          <select
            aria-label="Нужно мест"
            value={item.places}
            disabled={busy}
            onChange={(e) => edit({ places: Number(e.target.value) })}
          >
            {[1, 2, 3, 4].map((n) => (
              <option key={n} value={n}>
                {seats(n)}
              </option>
            ))}
          </select>
        )}
        {item.muted ? (
          <button className="link" onClick={profile}>
            Включить в профиле
          </button>
        ) : (
          <button className="link" disabled={busy} onClick={() => edit({ paused: !item.paused })}>
            {item.paused ? (
              <>
                <Play />
                Возобновить
              </>
            ) : (
              <>
                <Pause />
                Приостановить
              </>
            )}
          </button>
        )}
        <button className="link" onClick={visit}>
          Расписание
        </button>
      </div>
      {error && (
        <small role="alert" className="error">
          {error}
        </small>
      )}
    </article>
  )
}

export function Subscriptions({
  items,
  remove,
  visit,
  profile,
  refresh,
}: {
  items: Subscription[]
  remove: (s: Subscription) => void
  visit: (s: Subscription) => void
  profile: () => void
  refresh: () => void
}) {
  return (
    <div className="watch-list">
      {[true, false].map((seat) => {
        const list = items.filter((s) => !!s.time === seat)
        return (
          <section key={String(seat)}>
            <h3>
              {seat ? <BellRing /> : <CalendarDays />}
              {seat ? 'Свободные места' : 'Открытие продаж'}
              <span>
                {list.length} из {seat ? 7 : 3}
              </span>
            </h3>
            {list.map((s) => (
              <WatchCard
                key={s.id}
                item={s}
                remove={() => remove(s)}
                visit={() => visit(s)}
                profile={profile}
                refresh={refresh}
              />
            ))}
          </section>
        )
      })}
    </div>
  )
}
