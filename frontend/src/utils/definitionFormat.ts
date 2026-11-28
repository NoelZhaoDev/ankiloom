import type { DefinitionCandidate } from '../api/client'

export type DefinitionDisplayMode = 'bilingual' | 'translation' | 'original'
export type DefinitionJoinStyle = 'newline' | 'semicolon'

export interface NormalizedDefinitionItem {
  id: string
  text: string
  pos: string | null
  originalText: string | null
  translation: string | null
  senseKey: string | null
  sourceDict: string
  sourceLabel: string
}

/**
 * Normalize backend `definition_items` (with fallback to legacy `definitions: string[]`).
 * Soft-splits legacy `"译文 — 原文"` strings when structured fields are absent.
 */
export function normalizeDefinitionCandidates(
  items?: DefinitionCandidate[],
  legacyDefinitions?: string[],
): NormalizedDefinitionItem[] {
  if (items && items.length > 0) {
    return items
      .filter((item) => item.text && item.text.trim().length > 0)
      .map((item, idx) => {
        const text = item.text.trim()
        let originalText = item.original_text?.trim() || null
        let translation = item.translation?.trim() || null
        if (!originalText && !translation && text.includes(' — ')) {
          const [left, ...rest] = text.split(' — ')
          translation = left.trim() || null
          originalText = rest.join(' — ').trim() || null
        }
        const sourceDict = (item.source_dict || item.source || 'dict').trim()
        const sourceLabel = (item.source_label || sourceDict).trim()
        return {
          id: item.id?.trim() || `def_${idx + 1}`,
          text,
          pos: item.pos?.trim() || null,
          originalText,
          translation,
          senseKey: item.sense_key?.trim() || null,
          sourceDict,
          sourceLabel,
        }
      })
  }

  return (legacyDefinitions ?? [])
    .map((raw) => raw.trim())
    .filter(Boolean)
    .map((text, idx) => {
      let originalText: string | null = null
      let translation: string | null = null
      if (text.includes(' — ')) {
        const [left, ...rest] = text.split(' — ')
        translation = left.trim() || null
        originalText = rest.join(' — ').trim() || null
      }
      return {
        id: `def_${idx + 1}`,
        text,
        pos: null,
        originalText,
        translation,
        senseKey: null,
        sourceDict: 'default',
        sourceLabel: '词典',
      }
    })
}

export function hasBilingualDefinitions(items: NormalizedDefinitionItem[]): boolean {
  return items.some((item) => Boolean(item.originalText && item.translation))
}

function withPosPrefix(pos: string | null, body: string): string {
  const trimmedBody = body.trim()
  if (!pos || !trimmedBody) return trimmedBody
  const cleanPos = pos.trim()
  const lowerBody = trimmedBody.toLowerCase()
  const lowerPos = cleanPos.toLowerCase()
  if (
    lowerBody.startsWith(`${lowerPos} `) ||
    lowerBody.startsWith(`${lowerPos}. `) ||
    lowerBody.startsWith(`[${lowerPos}]`)
  ) {
    return trimmedBody
  }
  return `${cleanPos} ${trimmedBody}`
}

export function formatSingleDefinition(
  item: NormalizedDefinitionItem,
  mode: DefinitionDisplayMode,
  includePos = true,
): string {
  let body: string
  if (mode === 'translation') {
    body = item.translation || item.originalText || item.text
  } else if (mode === 'original') {
    body = item.originalText || item.translation || item.text
  } else {
    if (item.translation && item.originalText) {
      body = `${item.translation} — ${item.originalText}`
    } else {
      body = item.text
    }
  }
  return includePos ? withPosPrefix(item.pos, body) : body.trim()
}

export function assembleDefinitionsText(
  selectedItems: NormalizedDefinitionItem[],
  mode: DefinitionDisplayMode,
  joinStyle: DefinitionJoinStyle,
  includePos = true,
): string {
  const formatted: string[] = []
  const seen = new Set<string>()
  for (const item of selectedItems) {
    const line = formatSingleDefinition(item, mode, includePos)
    if (line && !seen.has(line)) {
      seen.add(line)
      formatted.push(line)
    }
  }
  return formatted.join(joinStyle === 'newline' ? '\n' : '; ')
}

export function extractUniquePos(selectedItems: NormalizedDefinitionItem[]): string {
  const unique: string[] = []
  const seenLower = new Set<string>()
  for (const item of selectedItems) {
    const cleaned = item.pos?.trim()
    if (!cleaned) continue
    const lower = cleaned.toLowerCase()
    if (!seenLower.has(lower)) {
      seenLower.add(lower)
      unique.push(cleaned)
    }
  }
  return unique.join(' / ')
}
