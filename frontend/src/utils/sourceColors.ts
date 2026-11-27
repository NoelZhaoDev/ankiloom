export interface SourceColorStyle {
  badge: string
  selectedBadge: string
  dot: string
  accentBorder: string
  chipBorder: string
}

/**
 * High-contrast dual-theme source palettes:
 * - Light mode: crisp pastel tint + dark hue text; selected pill has dark bg -> light tint badge.
 * - Dark mode: translucent mid-tone fill + luminous hue text; selected pill has light bg
 *   (`dark:bg-stone-100`) -> deep hue text badge so contrast stays >= 7:1 in BOTH themes.
 */
const SOURCE_PALETTES: SourceColorStyle[] = [
  {
    badge:
      'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-500/20 dark:text-blue-200 dark:border-blue-400/40',
    selectedBadge:
      'bg-blue-500/30 text-blue-100 border-blue-400/50 dark:bg-blue-600/15 dark:text-blue-800 dark:border-blue-600/35',
    dot: 'bg-blue-500 dark:bg-blue-400',
    accentBorder: 'border-l-blue-500 dark:border-l-blue-400',
    chipBorder:
      'border-blue-200/90 hover:border-blue-300 dark:border-blue-500/40 dark:hover:border-blue-400/70',
  },
  {
    badge:
      'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-500/20 dark:text-emerald-200 dark:border-emerald-400/40',
    selectedBadge:
      'bg-emerald-500/30 text-emerald-100 border-emerald-400/50 dark:bg-emerald-600/15 dark:text-emerald-800 dark:border-emerald-600/35',
    dot: 'bg-emerald-500 dark:bg-emerald-400',
    accentBorder: 'border-l-emerald-500 dark:border-l-emerald-400',
    chipBorder:
      'border-emerald-200/90 hover:border-emerald-300 dark:border-emerald-500/40 dark:hover:border-emerald-400/70',
  },
  {
    badge:
      'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-500/20 dark:text-amber-200 dark:border-amber-400/40',
    selectedBadge:
      'bg-amber-500/30 text-amber-100 border-amber-400/50 dark:bg-amber-600/15 dark:text-amber-900 dark:border-amber-600/35',
    dot: 'bg-amber-500 dark:bg-amber-400',
    accentBorder: 'border-l-amber-500 dark:border-l-amber-400',
    chipBorder:
      'border-amber-200/90 hover:border-amber-300 dark:border-amber-500/40 dark:hover:border-amber-400/70',
  },
  {
    badge:
      'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-500/20 dark:text-rose-200 dark:border-rose-400/40',
    selectedBadge:
      'bg-rose-500/30 text-rose-100 border-rose-400/50 dark:bg-rose-600/15 dark:text-rose-800 dark:border-rose-600/35',
    dot: 'bg-rose-500 dark:bg-rose-400',
    accentBorder: 'border-l-rose-500 dark:border-l-rose-400',
    chipBorder:
      'border-rose-200/90 hover:border-rose-300 dark:border-rose-500/40 dark:hover:border-rose-400/70',
  },
  {
    badge:
      'bg-purple-50 text-purple-700 border-purple-200 dark:bg-purple-500/20 dark:text-purple-200 dark:border-purple-400/40',
    selectedBadge:
      'bg-purple-500/30 text-purple-100 border-purple-400/50 dark:bg-purple-600/15 dark:text-purple-800 dark:border-purple-600/35',
    dot: 'bg-purple-500 dark:bg-purple-400',
    accentBorder: 'border-l-purple-500 dark:border-l-purple-400',
    chipBorder:
      'border-purple-200/90 hover:border-purple-300 dark:border-purple-500/40 dark:hover:border-purple-400/70',
  },
  {
    badge:
      'bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-cyan-500/20 dark:text-cyan-200 dark:border-cyan-400/40',
    selectedBadge:
      'bg-cyan-500/30 text-cyan-100 border-cyan-400/50 dark:bg-cyan-600/15 dark:text-cyan-900 dark:border-cyan-600/35',
    dot: 'bg-cyan-500 dark:bg-cyan-400',
    accentBorder: 'border-l-cyan-500 dark:border-l-cyan-400',
    chipBorder:
      'border-cyan-200/90 hover:border-cyan-300 dark:border-cyan-500/40 dark:hover:border-cyan-400/70',
  },
  {
    badge:
      'bg-orange-50 text-orange-800 border-orange-200 dark:bg-orange-500/20 dark:text-orange-200 dark:border-orange-400/40',
    selectedBadge:
      'bg-orange-500/30 text-orange-100 border-orange-400/50 dark:bg-orange-600/15 dark:text-orange-900 dark:border-orange-600/35',
    dot: 'bg-orange-500 dark:bg-orange-400',
    accentBorder: 'border-l-orange-500 dark:border-l-orange-400',
    chipBorder:
      'border-orange-200/90 hover:border-orange-300 dark:border-orange-500/40 dark:hover:border-orange-400/70',
  },
  {
    badge:
      'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-500/20 dark:text-teal-200 dark:border-teal-400/40',
    selectedBadge:
      'bg-teal-500/30 text-teal-100 border-teal-400/50 dark:bg-teal-600/15 dark:text-teal-900 dark:border-teal-600/35',
    dot: 'bg-teal-500 dark:bg-teal-400',
    accentBorder: 'border-l-teal-500 dark:border-l-teal-400',
    chipBorder:
      'border-teal-200/90 hover:border-teal-300 dark:border-teal-500/40 dark:hover:border-teal-400/70',
  },
]

const LLM_PALETTE: SourceColorStyle = {
  badge:
    'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200 dark:bg-fuchsia-500/20 dark:text-fuchsia-200 dark:border-fuchsia-400/40',
  selectedBadge:
    'bg-fuchsia-500/30 text-fuchsia-100 border-fuchsia-400/50 dark:bg-fuchsia-600/15 dark:text-fuchsia-800 dark:border-fuchsia-600/35',
  dot: 'bg-fuchsia-500 dark:bg-fuchsia-400',
  accentBorder: 'border-l-fuchsia-500 dark:border-l-fuchsia-400',
  chipBorder:
    'border-fuchsia-200/90 hover:border-fuchsia-300 dark:border-fuchsia-500/40 dark:hover:border-fuchsia-400/70',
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
 * on-demand toggles, and raw HTML accordion headers stay visually linked in Light & Dark modes.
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
