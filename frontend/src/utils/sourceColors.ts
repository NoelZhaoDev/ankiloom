export interface SourceColorStyle {
  badge: string
  selectedBadge: string
  dot: string
  accentBorder: string
  chipBorder: string
}

const SOURCE_PALETTES: SourceColorStyle[] = [
  {
    badge:
      'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-800/80',
    selectedBadge:
      'bg-indigo-500/25 text-indigo-100 border-indigo-400/40 dark:bg-indigo-400/25 dark:text-indigo-100',
    dot: 'bg-indigo-500 dark:bg-indigo-400',
    accentBorder: 'border-l-indigo-400 dark:border-l-indigo-500',
    chipBorder:
      'border-indigo-200/80 hover:border-indigo-300 dark:border-indigo-800/60 dark:hover:border-indigo-700',
  },
  {
    badge:
      'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/80',
    selectedBadge:
      'bg-emerald-500/25 text-emerald-100 border-emerald-400/40 dark:bg-emerald-400/25 dark:text-emerald-100',
    dot: 'bg-emerald-500 dark:bg-emerald-400',
    accentBorder: 'border-l-emerald-400 dark:border-l-emerald-500',
    chipBorder:
      'border-emerald-200/80 hover:border-emerald-300 dark:border-emerald-800/60 dark:hover:border-emerald-700',
  },
  {
    badge:
      'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/80',
    selectedBadge:
      'bg-amber-500/25 text-amber-100 border-amber-400/40 dark:bg-amber-400/25 dark:text-amber-100',
    dot: 'bg-amber-500 dark:bg-amber-400',
    accentBorder: 'border-l-amber-400 dark:border-l-amber-500',
    chipBorder:
      'border-amber-200/80 hover:border-amber-300 dark:border-amber-800/60 dark:hover:border-amber-700',
  },
  {
    badge:
      'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/80',
    selectedBadge:
      'bg-rose-500/25 text-rose-100 border-rose-400/40 dark:bg-rose-400/25 dark:text-rose-100',
    dot: 'bg-rose-500 dark:bg-rose-400',
    accentBorder: 'border-l-rose-400 dark:border-l-rose-500',
    chipBorder:
      'border-rose-200/80 hover:border-rose-300 dark:border-rose-800/60 dark:hover:border-rose-700',
  },
  {
    badge:
      'bg-violet-50 text-violet-700 border-violet-200 dark:bg-violet-950/60 dark:text-violet-300 dark:border-violet-800/80',
    selectedBadge:
      'bg-violet-500/25 text-violet-100 border-violet-400/40 dark:bg-violet-400/25 dark:text-violet-100',
    dot: 'bg-violet-500 dark:bg-violet-400',
    accentBorder: 'border-l-violet-400 dark:border-l-violet-500',
    chipBorder:
      'border-violet-200/80 hover:border-violet-300 dark:border-violet-800/60 dark:hover:border-violet-700',
  },
  {
    badge:
      'bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-cyan-950/60 dark:text-cyan-300 dark:border-cyan-800/80',
    selectedBadge:
      'bg-cyan-500/25 text-cyan-100 border-cyan-400/40 dark:bg-cyan-400/25 dark:text-cyan-100',
    dot: 'bg-cyan-500 dark:bg-cyan-400',
    accentBorder: 'border-l-cyan-400 dark:border-l-cyan-500',
    chipBorder:
      'border-cyan-200/80 hover:border-cyan-300 dark:border-cyan-800/60 dark:hover:border-cyan-700',
  },
  {
    badge:
      'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-950/60 dark:text-teal-300 dark:border-teal-800/80',
    selectedBadge:
      'bg-teal-500/25 text-teal-100 border-teal-400/40 dark:bg-teal-400/25 dark:text-teal-100',
    dot: 'bg-teal-500 dark:bg-teal-400',
    accentBorder: 'border-l-teal-400 dark:border-l-teal-500',
    chipBorder:
      'border-teal-200/80 hover:border-teal-300 dark:border-teal-800/60 dark:hover:border-teal-700',
  },
  {
    badge:
      'bg-orange-50 text-orange-800 border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-800/80',
    selectedBadge:
      'bg-orange-500/25 text-orange-100 border-orange-400/40 dark:bg-orange-400/25 dark:text-orange-100',
    dot: 'bg-orange-500 dark:bg-orange-400',
    accentBorder: 'border-l-orange-400 dark:border-l-orange-500',
    chipBorder:
      'border-orange-200/80 hover:border-orange-300 dark:border-orange-800/60 dark:hover:border-orange-700',
  },
]

const LLM_PALETTE: SourceColorStyle = {
  badge:
    'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200 dark:bg-fuchsia-950/60 dark:text-fuchsia-300 dark:border-fuchsia-800/80',
  selectedBadge:
    'bg-fuchsia-500/25 text-fuchsia-100 border-fuchsia-400/40 dark:bg-fuchsia-400/25 dark:text-fuchsia-100',
  dot: 'bg-fuchsia-500 dark:bg-fuchsia-400',
  accentBorder: 'border-l-fuchsia-400 dark:border-l-fuchsia-500',
  chipBorder:
    'border-fuchsia-200/80 hover:border-fuchsia-300 dark:border-fuchsia-800/60 dark:hover:border-fuchsia-700',
}

function hashString(input: string): number {
  let hash = 2166136261
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return hash >>> 0
}

/**
 * Deterministic visual palette per dictionary source so IPA chips, example badges,
 * on-demand toggles, and raw HTML accordion headers stay visually linked.
 */
export function getSourceColorStyle(
  sourceKey: string | null | undefined,
  orderedSourceIds?: string[],
): SourceColorStyle {
  const key = (sourceKey || 'default').trim().toLowerCase()
  if (key === 'llm_generated' || key === 'ai') {
    return LLM_PALETTE
  }
  if (orderedSourceIds && orderedSourceIds.length > 0) {
    const idx = orderedSourceIds.findIndex((id) => id.toLowerCase() === key)
    if (idx >= 0) {
      return SOURCE_PALETTES[idx % SOURCE_PALETTES.length]
    }
  }
  return SOURCE_PALETTES[hashString(key) % SOURCE_PALETTES.length]
}
