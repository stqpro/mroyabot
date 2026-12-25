import { useState, useEffect, useRef } from 'react'
import { Monitor, Sun, Moon, RefreshCw } from 'lucide-react'
import { haptic } from './telegram'

const options = [
  ['auto', 'Авто', Monitor],
  ['light', 'Светлая', Sun],
  ['dark', 'Тёмная', Moon],
] as const
const key = 'mroyabot.theme'
type Theme = (typeof options)[number][0]

export function readTheme(): Theme {
  try {
    const saved = localStorage.getItem(key)
    return options.find(([value]) => value === saved)?.[0] ?? 'auto'
  } catch {
    return 'auto'
  }
}

export function ThemePicker({ value, change }: { value: Theme; change: (theme: Theme) => void }) {
  return (
    <section className="theme-picker stack">
      <strong>Оформление</strong>
      <div className="modes" aria-label="Тема приложения">
        {options.map(([id, label, Icon]) => (
          <button
            key={id}
            aria-pressed={id === value}
            onClick={() => {
              try {
                localStorage.setItem(key, id)
              } catch {
                /* Private browsing can disable storage. */
              }
              haptic()
              change(id)
            }}
          >
            <Icon />
            {label}
          </button>
        ))}
      </div>
      <small>В режиме «Авто» используется тема Telegram.</small>
    </section>
  )
}

export function PullRefresh({ refresh }: { refresh: () => void }) {
  const [offset, setOffset] = useState(0)
  const callback = useRef(refresh)
  callback.current = refresh
  useEffect(() => {
    let origin: Touch | undefined
    let amount = 0
    const reset = () => {
      origin = undefined
      amount = 0
      setOffset(0)
    }
    const start = (event: TouchEvent) => {
      reset()
      if (
        window.scrollY <= 0 &&
        event.touches.length === 1 &&
        !document.querySelector('dialog[open]') &&
        !(event.target as Element).closest('input,select,nav,dialog')
      )
        origin = event.touches[0]
    }
    const move = (event: TouchEvent) => {
      if (!origin) return
      if (event.touches.length !== 1) return reset()
      const finger = event.touches[0]
      const dy = finger.clientY - origin.clientY
      if (dy < 0 || window.scrollY > 0 || Math.abs(finger.clientX - origin.clientX) > dy) return reset()
      if (dy < 8) {
        amount = 0
        setOffset(0)
        return
      }
      if (event.cancelable) event.preventDefault()
      amount = Math.min(110, dy)
      setOffset(amount)
    }
    const finish = () => {
      if (amount >= 80) {
        haptic()
        callback.current()
      }
      reset()
    }
    document.addEventListener('touchstart', start, { passive: true })
    document.addEventListener('touchmove', move, { passive: false })
    document.addEventListener('touchend', finish)
    document.addEventListener('touchcancel', reset)
    return () => {
      document.removeEventListener('touchstart', start)
      document.removeEventListener('touchmove', move)
      document.removeEventListener('touchend', finish)
      document.removeEventListener('touchcancel', reset)
    }
  }, [])
  return offset > 0 ? (
    <div className="pull" role="status">
      <RefreshCw style={{ transform: 'rotate(' + offset * 3 + 'deg)' }} />
      {offset >= 80 ? 'Отпустите для обновления' : 'Потяните вниз'}
    </div>
  ) : null
}
