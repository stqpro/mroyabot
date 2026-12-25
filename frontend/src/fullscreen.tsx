import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Maximize, Minimize } from 'lucide-react'
import { tg } from './api'
import { haptic } from './telegram'

const client = tg
const supported = Boolean(
  client?.initData &&
  client.isVersionAtLeast?.('8.0') &&
  client.requestFullscreen &&
  client.exitFullscreen,
)

export function useTelegramScreen(dark: boolean) {
  const [full, setFull] = useState(!!client?.isFullscreen)
  const [pending, setPending] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState('')
  const timeout = useRef<number>()
  const automatic = useRef(false)

  // Always take the actual state from Telegram, including changes from its own menu.
  function sync() {
    automatic.current = false
    clearTimeout(timeout.current)
    setPending(false)
    setFull(!!client?.isFullscreen)
    setError('')
  }

  function failed(event?: { error?: string }) {
    const launching = automatic.current
    sync()
    if (event?.error === 'ALREADY_FULLSCREEN' || (launching && client?.isFullscreen)) return
    if (event?.error === 'UNSUPPORTED') setUnavailable(true)
    if (launching) client?.expand()
    else setError('Не удалось переключить режим экрана.')
  }

  function change(enter: boolean, auto = false) {
    automatic.current = auto
    setError('')
    setPending(true)
    // Some WebViews expose the API but never acknowledge a request.
    timeout.current = window.setTimeout(failed, 4000)
    try {
      if (enter) client?.requestFullscreen?.()
      else client?.exitFullscreen?.()
    } catch {
      failed()
    }
  }

  useEffect(() => {
    if (!client) return
    client.ready()
    if (!supported) {
      if (!client.isFullscreen) client.expand()
      return
    }
    client.onEvent('fullscreenChanged', sync)
    client.onEvent('fullscreenFailed', failed)
    // Only on launch. Leaving fullscreen must survive tab and theme changes.
    if (!client.isFullscreen) change(true, true)
    return () => {
      clearTimeout(timeout.current)
      client.offEvent('fullscreenChanged', sync)
      client.offEvent('fullscreenFailed', failed)
    }
  }, [])

  useLayoutEffect(() => {
    const root = document.documentElement
    root.toggleAttribute('data-fullscreen', full)
    return () => root.removeAttribute('data-fullscreen')
  }, [full])

  useEffect(() => {
    if (!supported) return
    try {
      // Telegram chooses the foreground of its transparent controls from this color.
      client?.setHeaderColor?.(dark ? '#101725' : '#f3f6fc')
    } catch {
      // Older WebViews may ignore custom colors.
    }
  }, [dark, full])

  function toggle() {
    haptic()
    change(!full)
  }

  return { full, pending, error, toggle, visible: supported && (!unavailable || full) }
}

export function FullscreenButton({
  full,
  pending,
  error,
  toggle,
  visible,
}: ReturnType<typeof useTelegramScreen>) {
  if (!visible) return null
  const label = full ? 'Выйти из полноэкранного режима' : 'На весь экран'
  return (
    <>
      <button
        className="icon screen-toggle"
        disabled={pending}
        onClick={toggle}
        aria-label={label}
        title={label}
      >
        {full ? <Minimize /> : <Maximize />}
      </button>
      {error && (
        <small className="screen-error" role="status">
          {error}
        </small>
      )}
    </>
  )
}
