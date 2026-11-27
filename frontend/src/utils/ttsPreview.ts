export const VOICE_PRESETS: Record<string, string[]> = {
  en: [
    'en-GB-SoniaNeural',
    'en-GB-RyanNeural',
    'en-US-JennyNeural',
    'en-US-GuyNeural',
    'en-US-AriaNeural',
  ],
  ja: ['ja-JP-NanamiNeural', 'ja-JP-KeitaNeural'],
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
