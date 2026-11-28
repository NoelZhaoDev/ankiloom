export interface VoicePresetItem {
  value: string
  label: string
}

export const VOICE_PRESET_ITEMS: Record<string, VoicePresetItem[]> = {
  en: [
    { value: 'en-GB-SoniaNeural', label: 'en-GB-SoniaNeural（英音·女）' },
    { value: 'en-GB-LibbyNeural', label: 'en-GB-LibbyNeural（英音·女）' },
    { value: 'en-GB-RyanNeural', label: 'en-GB-RyanNeural（英音·男）' },
    { value: 'en-GB-ThomasNeural', label: 'en-GB-ThomasNeural（英音·男）' },
    { value: 'en-US-JennyNeural', label: 'en-US-JennyNeural（美音·女）' },
    { value: 'en-US-AriaNeural', label: 'en-US-AriaNeural（美音·女）' },
    { value: 'en-US-AvaNeural', label: 'en-US-AvaNeural（美音·女）' },
    { value: 'en-US-EmmaNeural', label: 'en-US-EmmaNeural（美音·女）' },
    { value: 'en-US-GuyNeural', label: 'en-US-GuyNeural（美音·男）' },
    { value: 'en-US-AndrewNeural', label: 'en-US-AndrewNeural（美音·男）' },
    { value: 'en-US-BrianNeural', label: 'en-US-BrianNeural（美音·男）' },
    { value: 'en-US-ChristopherNeural', label: 'en-US-ChristopherNeural（美音·男）' },
    { value: 'en-AU-NatashaNeural', label: 'en-AU-NatashaNeural（澳音·女）' },
    { value: 'en-AU-WilliamNeural', label: 'en-AU-WilliamNeural（澳音·男）' },
  ],
  ja: [
    { value: 'ja-JP-NanamiNeural', label: 'ja-JP-NanamiNeural（日语·女）' },
    { value: 'ja-JP-KeitaNeural', label: 'ja-JP-KeitaNeural（日语·男）' },
  ],
}

export const VOICE_PRESETS: Record<string, string[]> = Object.fromEntries(
  Object.entries(VOICE_PRESET_ITEMS).map(([lang, items]) => [
    lang,
    items.map((item) => item.value),
  ]),
)

export function getVoicePresetItemsForLang(lang: string): VoicePresetItem[] {
  const norm = lang.trim().toLowerCase()
  return VOICE_PRESET_ITEMS[norm] ?? VOICE_PRESET_ITEMS.en
}

export function formatVoiceOptionLabel(voice: string, lang?: string): string {
  const trimmed = voice.trim()
  if (!trimmed) return ''
  if (lang) {
    const found = getVoicePresetItemsForLang(lang).find((item) => item.value === trimmed)
    if (found) return found.label
  }
  for (const items of Object.values(VOICE_PRESET_ITEMS)) {
    const found = items.find((item) => item.value === trimmed)
    if (found) return found.label
  }
  return trimmed
}

function fnv1aHex(input: string): string {
  let h1 = 0x811c9dc5
  let h2 = 0x811c9dc5
  for (let i = 0; i < input.length; i += 1) {
    const c = input.charCodeAt(i)
    h1 ^= c
    h1 = Math.imul(h1, 0x01000193)
    h2 ^= c ^ (i & 0xff)
    h2 = Math.imul(h2, 0x01000193)
  }
  return (h1 >>> 0).toString(16).padStart(8, '0') + (h2 >>> 0).toString(16).padStart(8, '0')
}

export function getVoiceOptionsForLang(lang: string, configuredVoice?: string): string[] {
  const norm = lang.trim().toLowerCase()
  const base = VOICE_PRESETS[norm] ?? VOICE_PRESETS.en
  if (configuredVoice && configuredVoice.trim() && !base.includes(configuredVoice.trim())) {
    return [configuredVoice.trim(), ...base]
  }
  return base
}

/**
 * Build a deterministic virtual tts:// URI compatible with backend TTSService.resolve_uri.
 * Passing `fallback_text` to /api/media/stream lets the backend synthesize & cache on demand
 * for any edited example sentence + chosen voice without modifying backend API contracts.
 */
export function buildClientTtsUri(engine: string, voice: string, text: string): string {
  const safeEngine = (engine || 'edge_tts').replace(/[^A-Za-z0-9_.-]+/g, '_')
  const safeVoice = (voice || 'en-GB-SoniaNeural').replace(/[^A-Za-z0-9_.-]+/g, '_')
  const hash = `ui_${fnv1aHex(`${safeEngine}:${safeVoice}:${text.trim()}`)}`
  return `tts://${safeEngine}/${safeVoice}/${hash}`
}
