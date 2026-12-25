import { useState, type ReactNode } from 'react'
import {
  CornerUpLeft,
  ArrowRight,
  BusFront,
  LogOut,
  Phone,
  RefreshCw,
  TicketCheck,
  UserRound,
} from 'lucide-react'
import { request, type Journey, type TicketMode, type Route } from './api'
import { useData, Status } from './shared'
import { TripTools } from './planning'
import { countdown, dayLabel } from './dates'
import { haptic, useBackButton, useClosingConfirmation } from './telegram'

type Profile = { authenticated: false } | { authenticated: true; client_id: string; fio: string | null }

function Login({ done }: { done: () => void }) {
  const [phone, setPhone] = useState('+375')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  function editPhone() {
    if (busy) return
    setSent(false)
    setCode('')
    setError('')
  }
  useBackButton(sent ? editPhone : undefined)
  async function submit() {
    setBusy(true)
    setError('')
    try {
      if (sent) {
        await request('auth/verify', 'POST', { code })
        done()
      } else {
        await request('auth/sms', 'POST', { phone: phone.replace(/[ ()-]/g, '') })
        setSent(true)
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <h2>{sent ? 'Подтвердите вход' : 'Вход по SMS'}</h2>
      <small>
        {sent
          ? 'Код отправлен на ' + phone + '. Он действует 5 минут.'
          : 'Передадим номер prosta.by для отправки SMS. Вход действует и в чате. Бот сохраняет данные о поездках до отправления для напоминаний.'}
      </small>
      {sent ? (
        <label>
          Код из SMS
          <input
            key="code"
            disabled={busy}
            autoComplete="one-time-code"
            inputMode="numeric"
            pattern="[0-9]{3,10}"
            required
            maxLength={10}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </label>
      ) : (
        <label>
          Телефон
          <input
            key="phone"
            disabled={busy}
            type="tel"
            autoComplete="tel"
            required
            maxLength={24}
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
          />
        </label>
      )}
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
      <button className="action primary" disabled={busy}>
        {busy ? 'Подождите…' : sent ? 'Войти' : 'Получить код'}
      </button>
      {sent && (
        <button type="button" className="link" disabled={busy} onClick={editPhone}>
          Изменить номер или запросить новый код
        </button>
      )}
    </form>
  )
}

export function Account({ children, needsName = false }: { children?: ReactNode; needsName?: boolean }) {
  const [revision, setRevision] = useState(0)
  const refresh = () => setRevision((v) => v + 1)
  const { data, error } = useData<Profile>('profile', revision)
  const [name, setName] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  useBackButton(
    name !== undefined && data?.authenticated && data.fio
      ? () => {
          if (!busy) setName(undefined)
        }
      : undefined,
  )
  async function update(logout = false) {
    setBusy(true)
    setProblem('')
    try {
      if (logout) await request('auth/logout', 'POST')
      else await request('profile', 'PUT', { fio: name?.trim() })
      setName(undefined)
      refresh()
    } catch (e) {
      setProblem((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  if (!data && !error) return <Status retry={refresh} />
  if (data && !data.authenticated) return <Login done={refresh} />
  if (data && (!needsName || data.fio) && children) return <>{children}</>
  return (
    <div className="stack">
      {data ? (
        <>
          <div className="person">
            <i>
              <UserRound />
            </i>
            <div>
              <strong>{data.fio || 'Укажите фамилию'}</strong>
              <small>Клиент № {data.client_id}</small>
            </div>
          </div>
          {name !== undefined || !data.fio ? (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault()
                update()
              }}
            >
              <label>
                Фамилия пассажира
                <input
                  autoComplete="family-name"
                  required
                  maxLength={80}
                  value={name ?? ''}
                  placeholder="Иванов"
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <small>Кириллицей, как в документе. Фамилия нужна для бронирования.</small>
              <button className="action primary" disabled={busy || !name?.trim()}>
                Сохранить фамилию
              </button>
              {data.fio && (
                <button type="button" className="link" onClick={() => setName(undefined)}>
                  Назад
                </button>
              )}
            </form>
          ) : (
            <button className="action" onClick={() => setName(data.fio ?? '')}>
              Изменить фамилию
            </button>
          )}
        </>
      ) : (
        <Status error={error} retry={refresh} />
      )}
      {problem && (
        <span className="error" role="alert">
          {problem}
        </span>
      )}
      <button className="link" disabled={busy} onClick={() => update(true)}>
        <LogOut /> Выйти в приложении и чате
      </button>
    </div>
  )
}

type Ticket = Journey & {
  id: number
  time: string
  cancelled: boolean
  awaiting: boolean
  highlight?: boolean
  price: number | string | null
  pickup: string
  dropoff: string
  vehicle: string
  driver: string
  phone?: string
  has_phone?: boolean
}
const modes = { booking: 'Предстоящие', reserve: 'Резерв', archive: 'Архив' } as const

function ArchivePhone({ id }: { id: number }) {
  const [phone, show] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  async function reveal() {
    setLoading(true)
    setError('')
    try {
      const data = await request<{ phone: string }>('tickets/archive/' + id + '/phone')
      show(data.phone)
      haptic()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setLoading(false)
    }
  }
  return phone ? (
    <>
      <a href={'tel:' + phone}>{phone}</a>
      <button className="link" onClick={() => show('')}>
        Скрыть номер
      </button>
    </>
  ) : (
    <>
      <button className="link" disabled={loading} onClick={reveal}>
        {loading ? 'Загрузка…' : 'Показать номер'}
      </button>
      {error && (
        <small role="alert" className="error">
          {error}
        </small>
      )}
    </>
  )
}

export function Trips({
  mode,
  ticketRef,
  change,
  routes,
  search,
  reverse,
}: {
  mode: TicketMode
  ticketRef: string
  change: (m: TicketMode) => void
  routes: Route[]
  search: (r?: Route) => void
  reverse: (ticket: Journey) => void
}) {
  const [revision, setRevision] = useState(0)
  const [confirm, setConfirm] = useState<number>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useClosingConfirmation(busy)
  useBackButton(
    confirm !== undefined
      ? () => {
          if (!busy) setConfirm(undefined)
        }
      : undefined,
  )
  const { data, error: loadError } = useData<Ticket[]>(
    'tickets?mode=' + mode + (ticketRef ? '&ref=' + encodeURIComponent(ticketRef) : ''),
    revision,
  )
  const refresh = () => {
    setRevision((v) => v + 1)
    setConfirm(undefined)
  }
  async function cancel(id: number) {
    setBusy(true)
    setError('')
    try {
      await request('tickets/' + mode + '/' + id, 'DELETE')
      haptic('success')
    } catch (e) {
      haptic('error')
      setError((e as Error).message)
    } finally {
      refresh()
      setBusy(false)
    }
  }
  return (
    <div className="stack">
      <div className="modes">
        {(Object.keys(modes) as TicketMode[]).map((m) => (
          <button
            key={m}
            disabled={busy}
            aria-pressed={mode === m}
            onClick={() => {
              setConfirm(undefined)
              setError('')
              change(m)
            }}
          >
            {modes[m]}
          </button>
        ))}
        <button aria-label="Обновить поездки" disabled={busy} onClick={refresh}>
          <RefreshCw />
        </button>
      </div>
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
      {ticketRef && data && !data.some((t) => t.highlight) && (
        <small role="status">Ссылка устарела или поездка недоступна.</small>
      )}
      {!data ? (
        <Status error={loadError} retry={refresh} />
      ) : !data.length ? (
        <div className="empty">
          <TicketCheck />
          <h3>
            {mode === 'booking'
              ? 'Нет предстоящих поездок'
              : mode === 'reserve'
                ? 'Нет заявок в резерве'
                : 'Архив пока пуст'}
          </h3>
          <button className="action" onClick={() => search()}>
            К расписанию <ArrowRight />
          </button>
        </div>
      ) : (
        data.map((t) => (
          <article key={t.id} className="ticket stack" data-highlight={t.highlight}>
            <div className="line">
              <strong>
                {dayLabel(t.date, { day: 'numeric', month: 'long', year: 'numeric' })} · {t.time}
              </strong>
              <small>{t.cancelled ? 'Отменена' : '№ ' + t.id}</small>
            </div>
            <h2>
              {t.departure} → {t.destination}
            </h2>
            {mode === 'booking' && (
              <small className="booking-state">
                {t.awaiting ? 'Ожидает подтверждения' : 'Поездка подтверждена'}
              </small>
            )}
            {(t.pickup || t.dropoff) && (
              <small>
                {t.pickup || t.departure} → {t.dropoff || t.destination}
              </small>
            )}
            {t.vehicle && (
              <div className="detail">
                <BusFront />
                {t.vehicle}
              </div>
            )}
            {(t.driver || t.phone || t.has_phone) && (
              <div className="detail">
                <Phone />
                {t.driver}
                {mode === 'archive'
                  ? t.has_phone && <ArchivePhone id={t.id} />
                  : t.phone && <a href={'tel:' + t.phone}>{t.phone}</a>}
              </div>
            )}
            {t.price != null && t.price !== '' && <strong>{t.price} руб.</strong>}
            {mode === 'booking' &&
              !t.cancelled &&
              confirm !== t.id &&
              countdown(t.date, t.time, Date.now()) && <TripTools ticket={t} />}
            {confirm === t.id ? (
              <div className="warning">
                <strong>
                  {mode === 'booking' ? 'Отменить бронь' : 'Отменить резерв'} на {dayLabel(t.date)} в{' '}
                  {t.time}?
                </strong>
                <div className="line">
                  <button className="action" disabled={busy} onClick={() => setConfirm(undefined)}>
                    Оставить
                  </button>
                  <button className="action danger" disabled={busy} onClick={() => cancel(t.id)}>
                    Да, отменить
                  </button>
                </div>
              </div>
            ) : (
              <div className="line">
                {routes.some(([a, b]) => a === t.departure && b === t.destination) && (
                  <button className="link" onClick={() => search([t.departure, t.destination])}>
                    Повторить поиск
                  </button>
                )}
                {routes.some(([a, b]) => a === t.destination && b === t.departure) && (
                  <button className="link" onClick={() => reverse(t)}>
                    <CornerUpLeft />
                    Обратно
                  </button>
                )}
                {mode !== 'archive' && !t.cancelled && (
                  <button className="link destructive" disabled={busy} onClick={() => setConfirm(t.id)}>
                    {mode === 'booking' ? 'Отменить бронь' : 'Отменить резерв'}
                  </button>
                )}
              </div>
            )}
          </article>
        ))
      )}
    </div>
  )
}
