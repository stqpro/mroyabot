import { useEffect, useRef } from 'react'
import { tg } from './api'

export function haptic(kind: 'selection' | 'success' | 'error' = 'selection') {
  if (!tg?.isVersionAtLeast?.('6.1')) return
  try {
    const feedback = tg.HapticFeedback
    if (kind === 'selection') feedback?.selectionChanged()
    else feedback?.notificationOccurred(kind)
  } catch {
    // An unavailable native bridge must never turn a confirmed booking into an error.
  }
}

// A nested confirmation or SMS step temporarily takes precedence over its screen.
const handlers: Array<() => void> = []
const handleBack = () => handlers.at(-1)?.()

export function useBackButton(handler?: () => void) {
  const current = useRef(handler)
  current.current = handler
  const enabled = !!handler
  useEffect(() => {
    const back = tg?.BackButton
    if (!enabled || !back || !tg?.isVersionAtLeast?.('6.1')) return
    const press = () => current.current?.()
    handlers.push(press)
    if (handlers.length === 1) {
      back.onClick(handleBack)
      back.show()
    }
    return () => {
      handlers.splice(handlers.indexOf(press), 1)
      if (!handlers.length) {
        back.offClick(handleBack)
        back.hide()
      }
    }
  }, [enabled])
}

export function useClosingConfirmation(enabled: boolean) {
  useEffect(() => {
    if (!enabled || !tg?.isVersionAtLeast?.('6.2')) return
    tg.enableClosingConfirmation?.()
    return () => tg?.disableClosingConfirmation?.()
  }, [enabled])
}

// The signed API resolves the opaque reference for the current Telegram user.
export function launchRef() {
  const start = tg?.initDataUnsafe?.start_param
  return (
    new URLSearchParams(location.search).get('trip') ??
    (start?.startsWith('trip_') ? start.slice(5) : null)
  )
}
