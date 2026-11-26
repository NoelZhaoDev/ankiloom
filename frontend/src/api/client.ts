export type ProposalMode = 'create' | 'reloom'
export type ProposalStatus = 'PENDING' | 'ENRICHED' | 'APPROVED' | 'SYNCED' | 'SKIPPED' | 'ERROR'

export interface PronunciationCandidate {
  system: string
  variant: string | null
  value: string
  audio_uri: string | null
  source: string
}

export interface ExampleCandidate {
  id: string
  text: string
  translation: string | null
  audio_uri: string | null
  source: string
}

export interface SelectedFields {
  headword: string
  ipa: string
  word_audio_uri: string | null
  definition: string
  example_text: string
  example_translation: string
  example_audio_uri: string | null
  extra: Record<string, unknown>
}

export interface ParserTrace {
  tier_used: string | null
  cache_hit: boolean
  warnings: string[]
  open_raw_html: boolean
}

export interface CardProposal {
  proposal_id: string
  mode: ProposalMode
  domain: string
  lang: string
  context_hint: string | null
  status: ProposalStatus
  anki_note_id: number | null
  anki_card_ids: number[]
  raw_row: Record<string, unknown>
  selected_fields: SelectedFields
  candidates: {
    pronunciations: PronunciationCandidate[]
    examples: ExampleCandidate[]
    definitions: string[]
  }
  raw_html_refs: { dict_id: string; entry_key: string }[]
  parser_trace: ParserTrace
  error_code: string | null
  error_message: string | null
}

export interface ProposalCounts {
  total: number
  pending: number
  enriched: number
  approved: number
  synced: number
  skipped: number
}

export interface ProposalListResponse {
  items: CardProposal[]
  counts: ProposalCounts
}

export interface IntakeSummary {
  imported_count: number
  skipped_duplicate_count: number
  skipped_empty_count: number
  skipped_duplicates: string[]
  proposal_ids: string[]
  error_code: string | null
  message: string
}

export interface AnkiStatus {
  online: boolean
  connect_url: string
  error_code: string | null
  message: string
}

export interface RawHtmlEntry {
  dict_id: string
  entry_key: string
  html: string
}

export interface PushConflictItem {
  proposal_id: string
  headword: string
  error_code: string
  message: string
  existing_note_id?: number | null
}

export interface PushSummary {
  pushed_count: number
  failed_count: number
  conflicts: PushConflictItem[]
  error_code: string | null
  message: string
}

export interface SnapshotResult {
  file_path: string
  filename: string
  note_count: number
  message: string
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init)
  const text = await resp.text()
  let payload: Record<string, unknown> | null = null
  if (text) {
    try {
      payload = JSON.parse(text) as Record<string, unknown>
    } catch {
      payload = null
    }
  }
  if (!resp.ok) {
    const detail = payload?.detail
    const detailMsg =
      typeof detail === 'string'
        ? detail
        : typeof detail === 'object' && detail !== null && 'message' in detail
          ? String((detail as { message?: unknown }).message ?? '')
          : ''
    const payloadMsg = typeof payload?.message === 'string' ? payload.message : ''
    const fallbackText = text.trim().slice(0, 200)
    const msg = detailMsg || payloadMsg || (fallbackText ? `HTTP ${resp.status}: ${fallbackText}` : `HTTP ${resp.status}`)
    const err = new Error(msg) as Error & { status?: number; detail?: unknown }
    err.status = resp.status
    err.detail = detail
    throw err
  }
  if (text && payload === null) {
    throw new Error(`服务端返回了非 JSON 响应 (HTTP ${resp.status})`)
  }
  return (payload ?? {}) as T
}

export const api = {
  getAnkiStatus: () => requestJson<AnkiStatus>('/api/anki/status'),

  listProposals: (params?: { status?: ProposalStatus; mode?: ProposalMode }) => {
    const qs = new URLSearchParams()
    if (params?.status) qs.set('status', params.status)
    if (params?.mode) qs.set('mode', params.mode)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return requestJson<ProposalListResponse>(`/api/proposals${suffix}`)
  },

  getProposal: (id: string) => requestJson<CardProposal>(`/api/proposals/${id}`),

  getRawHtml: (id: string) =>
    requestJson<{ proposal_id: string; entries: RawHtmlEntry[] }>(`/api/proposals/${id}/raw-html`),

  patchProposal: (
    id: string,
    patch: {
      ipa?: string
      word_audio_uri?: string | null
      definition?: string
      example_id?: string
      example_text?: string
      example_translation?: string
      example_audio_uri?: string | null
    },
  ) =>
    requestJson<CardProposal>(`/api/proposals/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),

  approveProposal: (id: string) =>
    requestJson<CardProposal>(`/api/proposals/${id}/approve`, { method: 'POST' }),

  skipProposal: (id: string) =>
    requestJson<CardProposal>(`/api/proposals/${id}/skip`, { method: 'POST' }),

  generateExamples: (id: string) =>
    requestJson<CardProposal>(`/api/proposals/${id}/generate-examples`, { method: 'POST' }),

  intakePaste: (text: string, lang?: string, allowOfflineFallback = false) =>
    requestJson<IntakeSummary>('/api/intake/paste', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        lang,
        allow_offline_fallback: allowOfflineFallback,
      }),
    }),

  intakeFile: (file: File, lang?: string, allowOfflineFallback = false) => {
    const form = new FormData()
    form.append('file', file)
    if (lang) form.append('lang', lang)
    if (allowOfflineFallback) form.append('allow_offline_fallback', 'true')
    return requestJson<IntakeSummary>('/api/intake/file', {
      method: 'POST',
      body: form,
    })
  },

  pullFlagged: () =>
    requestJson<IntakeSummary>('/api/anki/pull-flagged', { method: 'POST' }),

  pushToAnki: () =>
    requestJson<PushSummary>('/api/anki/push', { method: 'POST' }),

  resolveConflict: (
    proposalId: string,
    action: 'recreate' | 'skip' | 'update_whitelist',
    existingNoteId?: number | null,
  ) =>
    requestJson<CardProposal>(`/api/anki/resolve-conflict`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        proposal_id: proposalId,
        action,
        existing_note_id: existingNoteId ?? null,
      }),
    }),

  exportSnapshot: () =>
    requestJson<SnapshotResult>('/api/snapshot/export', { method: 'POST' }),
}

export function mediaStreamUrl(uri: string, fallbackText?: string, lang?: string): string {
  const qs = new URLSearchParams({ uri })
  if (fallbackText) qs.set('fallback_text', fallbackText)
  if (lang) qs.set('lang', lang)
  return `/api/media/stream?${qs.toString()}`
}

export function subscribeProposalStream(
  proposalId: string,
  onProposalUpdate: (proposal: CardProposal) => void,
): () => void {
  const es = new EventSource(`/api/proposals/${proposalId}/stream`)
  es.addEventListener('proposal_updated', (evt) => {
    try {
      const data = JSON.parse((evt as MessageEvent).data) as CardProposal
      onProposalUpdate(data)
    } catch {
      // Ignore malformed heartbeat payloads
    }
  })
  es.onerror = () => {
    // Allow browser EventSource to handle transient disconnects gracefully
  }
  return () => es.close()
}
