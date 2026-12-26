import { useState } from 'react'
import { ChevronDown } from 'lucide-react'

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

export function TimeRange({
  from,
  to,
  onFromChange,
  onToChange,
}: {
  from: string
  to: string
  onFromChange: (value: string) => void
  onToChange: (value: string) => void
}) {
  // Some mobile WebViews keep :focus-visible after closing the native picker.
  const [touch, setTouch] = useState(false)
  return (
    <div
      className="times"
      data-touch={touch}
      onPointerDown={(e) => setTouch(e.pointerType === 'touch' || e.pointerType === 'pen')}
      onKeyDown={() => setTouch(false)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setTouch(false)
      }}
    >
      <Time24 label="Отправление с" value={from || '00:00'} change={onFromChange} />
      <Time24 label="До включительно" value={to || '23:59'} change={onToChange} />
    </div>
  )
}
