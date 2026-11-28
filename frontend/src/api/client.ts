export type ProposalMode = 'create' | 'reloom'
export type ProposalStatus = 'PENDING' | 'ENRICHED' | 'APPROVED' | 'SYNCED' | 'SKIPPED' | 'ERROR'
export type DictTier = 'L1_JSON' | 'L2_CSS' | 'L3_LLM'
export type TriggerMode = 'always' | 'fallback' | 'on_demand'
export type ModuleMode = 'always' | 'fallback' | 'on_demand' | 'off'
export type ModuleKey = 'ipa' | 'word_audio' | 'definition' | 'examples'
export type DedupMode = 'strict' | 'warn' | 'off'
export type DeliveryMode = 'ankiconnect' | 'apkg' | 'hybrid'
export type DeliveryChannel = 'ankiconnect' | 'apkg'
export type DeliveryModeSource = 'env' | 'yaml' | 'default'

export interface AuthStatus {
  auth_required: boolean
  authenticated: boolean
  media_ticket?: string | null
}

export interface ApkgExportBatch {
  batch_id: string
  filename: string
  file_path: string
  card_count: number
  media_count: number
  decks: string[]
  proposal_ids: string[]
  headwords: string[]
  created_at: string
  file_exists: boolean
  download_url: string
}

export interface ApkgExportSummary {
  batch_id: string | null
  filename: string | null
  card_count: number
  media_count: number
  decks: string[]
  skipped_reloom_count: number
  download_url: string | null
  message: string
}

export interface PronunciationCandidate {
  system: string
  variant: string | null
  value: string
  audio_uri: string | null
  source: string
  source_dict?: string
  source_label?: string
}

export interface ExampleCandidate {
  id: string
  text: string
  translation: string | null
  audio_uri: string | null
  sense_key?: string | null
  source: string
  source_dict?: string
  source_label?: string
}

export interface OnDemandDictInfo {
  id: string
  label: string
  tier: string
  triggered: boolean
}

export interface SelectedFields {
  headword: string
  ipa: string
  word_audio_uri: string | null
  pos?: string
  definition: string
  example_text: string
  example_translation: string
  example_audio_uri: string | null
  extra: Record<string, unknown>
}

export interface DefinitionCandidate {
  id?: string
  text: string
  pos?: string | null
  original_text?: string | null
  translation?: string | null
  sense_key?: string | null
  source: string
  source_dict?: string
  source_label?: string
}

export interface ParserTrace {
  tier_used: string | null
  cache_hit: boolean
  warnings: string[]
  open_raw_html: boolean
  sources_used?: string[]
  pending_l3_dicts?: string[]
  on_demand_fields?: Record<string, string[]>
  on_demand_available_fields?: Record<string, string[]>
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
    definition_items?: DefinitionCandidate[]
  }
  raw_html_refs: { dict_id: string; entry_key: string }[]
  available_on_demand_dicts?: OnDemandDictInfo[]
  parser_trace: ParserTrace
  existing_anki_count?: number
  allow_duplicate_push?: boolean
  error_code: string | null
  error_message: string | null
}

export interface OnDemandEnrichResult {
  proposal: CardProposal
  dict_id: string
  dict_label: string
  added_pronunciations: PronunciationCandidate[]
  added_definitions: string[]
  added_examples: ExampleCandidate[]
  added_count: number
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
  duplicate_warning_count?: number
  duplicate_warnings?: string[]
  proposal_ids: string[]
  error_code: string | null
  message: string
}

export interface AnkiStatus {
  online: boolean
  delivery_mode?: DeliveryMode
  configured_mode?: DeliveryMode
  mode_source?: DeliveryModeSource
  effective_channel?: DeliveryChannel
  anki_online?: boolean
  api_version?: number | null
  apkg_ready?: boolean
  can_push?: boolean
  can_export_apkg?: boolean
  connect_url: string
  error_code: string | null
  message: string
  reason?: string
}

export interface RawHtmlEntry {
  dict_id: string
  entry_key: string
  html: string
  asset_base_url?: string
  css_urls?: string[]
  js_urls?: string[]
}

export interface AnkiPreviewTemplate {
  lang: string
  deck?: string
  note_type: string
  card_name: string
  source: 'config' | 'anki' | 'anki_cache' | 'builtin'
  schema_source?: string
  identity_exact?: boolean
  front: string
  back: string
  css: string
  fields: Record<string, string>
  maps_pos?: boolean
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

export interface DictionarySourceConfig {
  id: string
  label: string
  enabled: boolean
  tier: DictTier
  trigger_mode: TriggerMode
  module_modes?: Partial<Record<ModuleKey, ModuleMode>>
  fallback_when: string[]
  raw_sqlite_path: string
  parser_version: string
  selectors: Record<string, string>
  regex_preserve_audio: string
}

export interface FieldPriorityConfig {
  ipa: string[]
  word_audio: string[]
  definition: string[]
  examples: string[]
}

export interface LanguageDictionariesConfig {
  sources: DictionarySourceConfig[]
  field_priority: FieldPriorityConfig
}

export interface SanitizedLLMProvider {
  base_url: string
  api_key: string
  api_key_is_env?: boolean
  api_key_configured?: boolean
  model: string
  timeout_sec: number
  max_retries: number
  supports_json_schema: boolean
  warmup_on_startup: boolean
}

export interface EditableExtraFieldConfig {
  key: string
  label: string
  multiline: boolean
  placeholder: string
  anki_field?: string | null
}

export interface SanitizedAppConfig {
  version: string
  config_path?: string
  storage?: {
    snapshot_export_dir?: string
  }
  runtime: {
    default_lang: string
    prefetch_window: number
    background_concurrency: number
    host: string
    port: number
  }
  auth?: {
    enabled?: boolean
    api_token_configured?: boolean
    cookie_max_age_days?: number
  }
  llm: {
    default_provider: string
    providers: Record<string, SanitizedLLMProvider>
    task_routing: Record<string, string>
  }
  tts: {
    enabled: boolean
    default_engine: string
    voices: Record<string, string>
    auto_generate_on_select: boolean
  }
  dictionaries: Record<string, LanguageDictionariesConfig>
  anki?: {
    delivery_mode?: DeliveryMode
    delivery_mode_source?: DeliveryModeSource
    apkg_history_limit?: number
    mappings?: Record<
      string,
      {
        deck?: string
        note_type?: string
        dedup_field?: string
        headword_field?: string | null
        dedup_mode?: DedupMode
        allow_duplicate?: boolean | null
        fields?: Record<string, string>
        reloom_updatable_fields?: string[]
        editable_extra_fields?: EditableExtraFieldConfig[]
      }
    >
  }
}

export interface ConfigValidationDetail {
  error_code?: string
  message?: string
  line?: number | null
  column?: number | null
  errors?: { loc: string; msg: string; type?: string }[]
}

export interface HealthProbeItem {
  id?: string
  lang?: string
  name: string
  tier?: string
  trigger_mode?: string
  status: 'ok' | 'warn' | 'error'
  latency_ms: number
  detail: string
}

export interface HealthCheckReport {
  status: 'ok' | 'degraded' | 'error'
  checked_at: string
  total_latency_ms: number
  anki: HealthProbeItem
  tts: HealthProbeItem
  llm_providers: HealthProbeItem[]
  dictionaries: HealthProbeItem[]
}

let onUnauthorizedCallback: (() => void) | null = null
let activeMediaTicket: string | null = null

export function setUnauthorizedHandler(cb: (() => void) | null): void {
  onUnauthorizedCallback = cb
}

export function setMediaTicket(ticket: string | null | undefined): void {
  const cleaned = typeof ticket === 'string' ? ticket.trim() : ''
  activeMediaTicket = cleaned || null
}

export function withMediaTicket(url: string): string {
  if (!activeMediaTicket) return url
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}mt=${encodeURIComponent(activeMediaTicket)}`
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
    if (resp.status === 401 && url !== '/api/auth/login') {
      activeMediaTicket = null
      onUnauthorizedCallback?.()
    }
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
  getAuthStatus: async () => {
    const res = await requestJson<AuthStatus>('/api/auth/status')
    setMediaTicket(res.media_ticket)
    return res
  },

  login: async (token: string) => {
    const res = await requestJson<{
      auth_required: boolean
      authenticated: boolean
      media_ticket?: string | null
      message?: string
    }>('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    })
    setMediaTicket(res.media_ticket)
    return res
  },

  logout: async () => {
    setMediaTicket(null)
    return requestJson<{ authenticated: boolean; message?: string }>('/api/auth/logout', {
      method: 'POST',
    })
  },

  getAnkiStatus: (force = false) =>
    requestJson<AnkiStatus>(force ? '/api/anki/status?force=true' : '/api/anki/status'),

  listProposals: (params?: { status?: ProposalStatus; mode?: ProposalMode }) => {
    const qs = new URLSearchParams()
    if (params?.status) qs.set('status', params.status)
    if (params?.mode) qs.set('mode', params.mode)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return requestJson<ProposalListResponse>(`/api/proposals${suffix}`)
  },

  getProposal: (id: string, opts?: { reaggregate?: boolean }) => {
    const suffix = opts?.reaggregate ? '?reaggregate=true' : ''
    return requestJson<CardProposal>(`/api/proposals/${id}${suffix}`)
  },

  reaggregateProposal: (id: string) =>
    requestJson<CardProposal>(`/api/proposals/${id}/reaggregate`, { method: 'POST' }),

  cloneProposal: (
    id: string,
    payload?: { context_hint?: string | null; reset_selection?: boolean },
  ) =>
    requestJson<CardProposal>(`/api/proposals/${id}/clone`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload ?? { reset_selection: true }),
    }),

  deleteProposal: (id: string) =>
    requestJson<{ deleted: boolean; proposal_id: string }>(`/api/proposals/${id}`, {
      method: 'DELETE',
    }),

  clearProposalsByStatus: (status: ProposalStatus) =>
    requestJson<{ deleted_count: number; status: string }>(
      `/api/proposals?status=${encodeURIComponent(status)}`,
      { method: 'DELETE' },
    ),

  enrichProposalWithDict: (proposalId: string, dictId: string, fields?: string[]) =>
    requestJson<OnDemandEnrichResult>(
      `/api/proposals/${proposalId}/enrich/${encodeURIComponent(dictId)}`,
      {
        method: 'POST',
        ...(fields
          ? {
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ fields }),
            }
          : {}),
      },
    ),

  removeProposalOnDemandDict: (proposalId: string, dictId: string, fields?: string[]) => {
    const qs = fields && fields.length > 0 ? `?fields=${encodeURIComponent(fields.join(','))}` : ''
    return requestJson<CardProposal>(
      `/api/proposals/${proposalId}/enrich/${encodeURIComponent(dictId)}${qs}`,
      { method: 'DELETE' },
    )
  },

  previewTts: (payload: { text: string; lang: string; voice?: string }) =>
    requestJson<{ audio_uri: string; voice: string; stream_url: string }>('/api/tts/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getRawHtml: (id: string) =>
    requestJson<{ proposal_id: string; entries: RawHtmlEntry[] }>(`/api/proposals/${id}/raw-html`),

  patchProposal: (
    id: string,
    patch: {
      ipa?: string
      word_audio_uri?: string | null
      pos?: string
      definition?: string
      example_id?: string
      example_text?: string
      example_translation?: string
      example_audio_uri?: string | null
      update_candidate_id?: string
      extra?: Record<string, unknown>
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

  exportApkg: () =>
    requestJson<ApkgExportSummary>('/api/anki/export-apkg', { method: 'POST' }),

  listApkgExports: (limit = 20) =>
    requestJson<{ items: ApkgExportBatch[] }>(`/api/anki/exports?limit=${limit}`),

  apkgDownloadUrl: (batchId: string) =>
    withMediaTicket(`/api/anki/exports/${encodeURIComponent(batchId)}/download`),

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

  getAnkiPreviewTemplate: (lang: string) =>
    requestJson<AnkiPreviewTemplate>(`/api/anki/preview-template?lang=${encodeURIComponent(lang)}`),

  previewProposalFields: (
    proposalId: string,
    overrides?: {
      pos?: string
      definition?: string
      ipa?: string
      word_audio_uri?: string | null
      example_text?: string
      example_translation?: string
      example_audio_uri?: string | null
      extra?: Record<string, unknown>
    },
  ) =>
    requestJson<{ proposal_id: string; deck?: string; note_type: string; fields: Record<string, string> }>(
      `/api/proposals/${proposalId}/preview-fields`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(overrides ?? {}),
      },
    ),

  exportSnapshot: (exportDir?: string) =>
    requestJson<SnapshotResult>('/api/snapshot/export', {
      method: 'POST',
      ...(exportDir !== undefined
        ? {
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ export_dir: exportDir || null }),
          }
        : {}),
    }),

  getConfig: () => requestJson<SanitizedAppConfig>('/api/config'),

  updateConfig: (payload: {
    dictionaries?: Record<string, LanguageDictionariesConfig>
    llm?: { default_provider?: string; task_routing?: Record<string, string> }
    tts?: {
      enabled?: boolean
      default_engine?: string
      auto_generate_on_select?: boolean
      voices?: Record<string, string>
    }
    anki?: {
      apkg_history_limit?: number
      mappings?: Record<
        string,
        {
          dedup_mode?: DedupMode
          allow_duplicate?: boolean | null
          headword_field?: string | null
        }
      >
    }
  }) =>
    requestJson<SanitizedAppConfig>('/api/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  getRawConfig: async (): Promise<string> => {
    const resp = await fetch('/api/config/raw')
    const text = await resp.text()
    if (!resp.ok) {
      throw new Error(text.trim().slice(0, 200) || `HTTP ${resp.status}`)
    }
    return text
  },

  updateRawConfig: (content: string) =>
    requestJson<{ status: string; config: SanitizedAppConfig }>('/api/config/raw', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    }),

  runHealthCheck: () =>
    requestJson<HealthCheckReport>('/api/health/check', { method: 'POST' }),
}

export function mediaStreamUrl(uri: string, fallbackText?: string, lang?: string): string {
  const qs = new URLSearchParams({ uri })
  if (fallbackText) qs.set('fallback_text', fallbackText)
  if (lang) qs.set('lang', lang)
  if (activeMediaTicket) qs.set('mt', activeMediaTicket)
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
