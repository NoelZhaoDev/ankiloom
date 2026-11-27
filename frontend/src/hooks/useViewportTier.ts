import { useEffect, useState } from 'react'

export type ViewportTier = 'wide' | 'medium' | 'narrow'

function detectTier(): ViewportTier {
  if (typeof window === 'undefined') return 'wide'
  const w = window.innerWidth
  if (w >= 1440) return 'wide'
  if (w >= 1024) return 'medium'
  return 'narrow'
}

export function useViewportTier(): ViewportTier {
  const [tier, setTier] = useState<ViewportTier>(detectTier)

  useEffect(() => {
    const wideMq = window.matchMedia('(min-width: 1440px)')
    const mediumMq = window.matchMedia('(min-width: 1024px)')

    const update = () => {
      if (wideMq.matches) {
        setTier('wide')
      } else if (mediumMq.matches) {
        setTier('medium')
      } else {
        setTier('narrow')
      }
    }

    update()
    wideMq.addEventListener('change', update)
    mediumMq.addEventListener('change', update)
    return () => {
      wideMq.removeEventListener('change', update)
      mediumMq.removeEventListener('change', update)
    }
  }, [])

  return tier
}
