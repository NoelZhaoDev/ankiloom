import { useEffect, useMemo, useRef } from 'react'
import type {
  AnkiStatus,
  DeliveryChannel,
  DeliveryMode,
  DeliveryModeSource,
} from '../api/client'

const HYBRID_POLL_INTERVAL_MS = 30_000
const FOCUS_DEBOUNCE_MS = 800

export interface DeliveryChannelState {
  configuredMode: DeliveryMode
  modeSource: DeliveryModeSource
  channel: DeliveryChannel
  ankiOnline: boolean
  canPush: boolean
  canExportApkg: boolean
  isHybrid: boolean
  reason: string
}

interface UseDeliveryChannelOptions {
  ankiStatus: AnkiStatus | null
  configuredMode: DeliveryMode
  enabled: boolean
  onRefresh: (force?: boolean) => Promise<unknown>
  onChannelChange?: (nextChannel: DeliveryChannel) => void
}

export function useDeliveryChannel({
  ankiStatus,
  configuredMode,
  enabled,
  onRefresh,
  onChannelChange,
}: UseDeliveryChannelOptions): DeliveryChannelState {
  const derived = useMemo<DeliveryChannelState>(() => {
    const mode: DeliveryMode =
      ankiStatus?.configured_mode ?? ankiStatus?.delivery_mode ?? configuredMode
    const modeSource: DeliveryModeSource = ankiStatus?.mode_source ?? 'default'
    const isHybrid = mode === 'hybrid'
    const ankiOnline = ankiStatus?.anki_online ?? ankiStatus?.online ?? false

    const channel: DeliveryChannel =
      ankiStatus?.effective_channel ??
      (mode === 'apkg'
        ? 'apkg'
        : isHybrid && ankiStatus !== null && !ankiOnline
          ? 'apkg'
          : 'ankiconnect')

    const canPush =
      ankiStatus?.can_push ??
      (mode === 'ankiconnect' ? true : isHybrid ? ankiOnline : false)

    const canExportApkg =
      ankiStatus?.can_export_apkg ?? (mode === 'apkg' || isHybrid)

    const reason = ankiStatus?.reason ?? ankiStatus?.message ?? ''

    return {
      configuredMode: mode,
      modeSource,
      channel,
      ankiOnline,
      canPush,
      canExportApkg,
      isHybrid,
      reason,
    }
  }, [ankiStatus, configuredMode])

  const prevChannelRef = useRef<DeliveryChannel | null>(null)
  const lastFocusProbeRef = useRef<number>(0)
  const onRefreshRef = useRef(onRefresh)
  const onChannelChangeRef = useRef(onChannelChange)

  useEffect(() => {
    onRefreshRef.current = onRefresh
  }, [onRefresh])

  useEffect(() => {
    onChannelChangeRef.current = onChannelChange
  }, [onChannelChange])

  // Notify once when effective channel transitions in hybrid mode (skip initial mount)
  useEffect(() => {
    if (ankiStatus === null) return
    if (!derived.isHybrid) {
      prevChannelRef.current = derived.channel
      return
    }
    if (prevChannelRef.current !== null && prevChannelRef.current !== derived.channel) {
      onChannelChangeRef.current?.(derived.channel)
    }
    prevChannelRef.current = derived.channel
  }, [ankiStatus, derived.channel, derived.isHybrid])

  // Hybrid-only background polling (30s while visible) + immediate re-probe on focus/visibility
  useEffect(() => {
    if (!enabled || !derived.isHybrid) return

    const triggerProbe = (force: boolean) => {
      const now = Date.now()
      if (now - lastFocusProbeRef.current < FOCUS_DEBOUNCE_MS) return
      lastFocusProbeRef.current = now
      void onRefreshRef.current(force)
    }

    const intervalId = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        void onRefreshRef.current(true)
      }
    }, HYBRID_POLL_INTERVAL_MS)

    const handleFocus = () => {
      triggerProbe(true)
    }

    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        triggerProbe(true)
      }
    }

    window.addEventListener('focus', handleFocus)
    document.addEventListener('visibilitychange', handleVisibility)

    return () => {
      window.clearInterval(intervalId)
      window.removeEventListener('focus', handleFocus)
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  }, [enabled, derived.isHybrid])

  return derived
}
