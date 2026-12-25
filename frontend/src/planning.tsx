import { useEffect, useState } from 'react'
import { CalendarPlus, Share2, CalendarSearch } from 'lucide-react'
import { request, tg, type Journey, type Day } from './api'
import { dayLabel, shift } from './dates'
import { useData } from './shared'
import { haptic } from './telegram'

// A new route, date or filter remounts this search. Only fetch the next week
// after checking the previous one, and stop at the first qualifying day.
export function FindNext({
  journey,
  last,
  filter,
  choose,
}: {
  journey: Journey
  last: string
  filter: { from: string; to: string; minimum: number }
  choose: (date: string) => void
}) {
  const [start, setStart] = useState('')
  const [skipped, setSkipped] = useState(false)
  const params = new URLSearchParams({
    ...journey,
    date: start,
    earliest: filter.from || '00:00',
    latest: filter.to || '23:59',
  })
  const { data, error } = useData<Day[]>(start ? 'calendar?' + params : null)
  const match = data?.find((day) => (day.max_places ?? 0) >= Math.max(1, filter.minimum))
  const incomplete =
    skipped || data?.some((day) => day.status === 'unknown' && (!match || day.date < match.date))
  const next = start && shift(start, 7)
  const more = !!(data && !match && next && next <= last)
  useEffect(() => {
    if (!more) return
    setSkipped(!!incomplete)
    setStart(next)
  }, [more, next, incomplete])
  if (journey.date >= last || (filter.to && filter.to < filter.from)) return null
  return (
    <div className="next-date">
      {!start ? (
        <button
          className="link"
          onClick={() => {
            haptic()
            setStart(shift(journey.date, 1))
          }}
        >
          <CalendarSearch />
          Найти ближайшую дату с местами
        </button>
      ) : (
        <>
          {match ? (
            <button className="action" onClick={() => choose(match.date)}>
              <CalendarSearch />
              {dayLabel(match.date)} · Есть места
            </button>
          ) : (
            <small role="status">
              {error ||
                (data && !more
                  ? 'До ' + dayLabel(last) + ' подходящих мест не найдено.'
                  : 'Проверяем даты с ' + dayLabel(start) + '…')}
            </small>
          )}
          {incomplete && <small>Часть дат не удалось проверить.</small>}
          <button
            className="link"
            onClick={() => {
              setStart('')
              setSkipped(false)
            }}
          >
            {(!data || more) && !error ? 'Остановить' : 'Скрыть'}
          </button>
        </>
      )}
    </div>
  )
}

export function TripTools({ ticket }: { ticket: Journey & { id: number; time: string } }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  async function send() {
    setBusy(true)
    setMessage('')
    try {
      const result = await request<{ message: string }>('tickets/' + ticket.id + '/calendar', 'POST')
      setMessage(result.message)
      haptic('success')
    } catch (error) {
      setMessage((error as Error).message)
      haptic('error')
    } finally {
      setBusy(false)
    }
  }
  function share() {
    const day = dayLabel(ticket.date, { day: 'numeric', month: 'long', year: 'numeric' })
    const text =
      ticket.departure +
      ' → ' +
      ticket.destination +
      '\n' +
      day +
      ' в ' +
      ticket.time +
      ' (минское время)'
    const url = 'https://t.me/share/url?' + new URLSearchParams({ url: 'https://prosta.by/', text })
    if (tg?.openTelegramLink && tg.isVersionAtLeast?.('6.1')) tg.openTelegramLink(url)
    else window.open(url, '_blank', 'noopener,noreferrer')
  }
  return (
    <>
      <div className="trip-tools">
        <button className="action" disabled={busy} onClick={send}>
          <CalendarPlus />
          {busy ? 'Отправляем…' : 'В календарь'}
        </button>
        <button className="action" onClick={share}>
          <Share2 />
          Поделиться
        </button>
      </div>
      <small role="status">{message || 'Для календаря бот пришлёт файл .ics в личный чат.'}</small>
    </>
  )
}
