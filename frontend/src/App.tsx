import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  mediaStreamUrl,
  setUnauthorizedHandler,
  subscribeProposalStream,
  withMediaTicket,
  type AnkiStatus,
  type CardProposal,
  type DeliveryMode,
  type ExampleCandidate,
  type IntakeSummary,
  type PronunciationCandidate,
  type RawHtmlEntry,
  type SanitizedAppConfig,
} from './api/client'
import { ApkgHistoryModal } from './components/ApkgHistoryModal'
import { AuthGateOverlay } from './components/AuthGateOverlay'
import { IntakeModal } from './components/IntakeModal'
import type { ResolvedExtraFieldItem } from './components/ExtraFieldsEditor'
import { QueueRail } from './components/QueueRail'
import { ReferencePane, type ReferenceTab } from './components/ReferencePane'
import {
  ReviewStage,
  type OnDemandDictModuleState,
  type OnDemandModule,
} from './components/ReviewStage'
import { SettingsDrawer } from './components/SettingsDrawer'
import { SnapshotModal } from './components/SnapshotModal'
import { TopBar } from './components/TopBar'
import { useDeliveryChannel } from './hooks/useDeliveryChannel'
import { useHotkeys } from './hooks/useHotkeys'
import { useTheme } from './hooks/useTheme'
import { useViewportTier } from './hooks/useViewportTier'
import type { NormalizedDefinitionItem } from './utils/definitionFormat'
import {
  applySenseExampleLinkage,
  orderExamples,
  type ExampleSortMode,
} from './utils/exampleSort'
import { buildClientTtsUri } from './utils/ttsPreview'

const PAGE_SIZE = 5

interface OnDemandRollbackSnapshot {
  ipa?: string
  word_audio_uri?: string | null
  definitionBefore?: string
  appendedDefinitionBlock?: string
  example_text?: string
  example_translation?: string
  example_audio_uri?: string | null
}

function isReviewableStatus(status: CardProposal['status']): boolean {
  return status === 'PENDING' || status === 'ENRICHED' || status === 'ERROR'
}

function escapeRegExp(val: string): string {
  return val.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function resolveAnkiFieldForExtraKey(
  fields: Record<string, string> | undefined,
  key: string,
  explicitAnkiField?: string | null,
): string | null {
  if (explicitAnkiField && explicitAnkiField.trim()) {
    return explicitAnkiField.trim()
  }
  if (!fields) return null
  const escaped = escapeRegExp(key)
  const re = new RegExp(`\\bselected_fields\\.extra(?:\\.${escaped}\\b|\\[['"]${escaped}['"]\\])`)
  for (const [fieldName, tpl] of Object.entries(fields)) {
    if (re.test(tpl)) {
      return fieldName
    }
  }
  return null
}

const BUILTIN_DEMO_WORDS: Record<string, string[]> = {
  demo_en: [
    'ephemeral',
    'serendipity',
    'ubiquitous',
    'resilient',
    'pragmatic',
    'meticulous',
    'eloquent',
    'nuance',
    'candid',
    'alleviate',
    'ambiguous',
    'catalyst',
    'empirical',
    'inevitable',
    'versatile',
  ],
  demo_ja: ['刹那', '曖昧', '木漏れ日', '余韻', '繊細', '斬新', '本質', '調和'],
}

export default function App() {
  const viewportTier = useViewportTier()
  const { isDark, toggleTheme } = useTheme()

  // Current batch queue (keeps PENDING/ENRICHED/APPROVED/SKIPPED/ERROR so QueueRail supports instant jump-back)
  const [queue, setQueue] = useState<CardProposal[]>([])
  const [activeProposalId, setActiveProposalId] = useState<string | null>(null)
  const [ankiStatus, setAnkiStatus] = useState<AnkiStatus | null>(null)
  const [loading, setLoading] = useState(true)

  const [ipaDraft, setIpaDraft] = useState('')
  const [posDraft, setPosDraft] = useState('')
  const [definitionDraft, setDefinitionDraft] = useState('')
  const [definitionError, setDefinitionError] = useState(false)
  const [includePosPrefix, setIncludePosPrefix] = useState(true)
  const [extraDrafts, setExtraDrafts] = useState<Record<string, string>>({})
  const dirtyExtraKeysRef = useRef<Set<string>>(new Set())
  const [examplePage, setExamplePage] = useState(0)
  const [exampleSortMode, setExampleSortMode] = useState<ExampleSortMode>('mixed')
  const [selectedSenseKeys, setSelectedSenseKeys] = useState<string[]>([])
  const [hasSelectedSenses, setHasSelectedSenses] = useState(false)
  const [onlySenseMatchedExamples, setOnlySenseMatchedExamples] = useState(false)

  // Layout panels & overlays (left rail collapsible even on wide >=1440px)
  const [intakeOpen, setIntakeOpen] = useState(false)
  const [settingsDrawerOpen, setSettingsDrawerOpen] = useState(false)
  const [snapshotModalOpen, setSnapshotModalOpen] = useState(false)
  const [apkgHistoryOpen, setApkgHistoryOpen] = useState(false)
  const [snapshotExportDir, setSnapshotExportDir] = useState('./data/snapshots')
  const [configRevision, setConfigRevision] = useState(0)
  const [authChecked, setAuthChecked] = useState(false)
  const [authRequired, setAuthRequired] = useState(false)
  const [authenticated, setAuthenticated] = useState(true)
  const [deliveryMode, setDeliveryMode] = useState<DeliveryMode>('hybrid')
  const [leftPaneOpen, setLeftPaneOpen] = useState(() => viewportTier === 'wide')
  const [rightPaneOpen, setRightPaneOpen] = useState(() => viewportTier !== 'narrow')
  const [referenceTab, setReferenceTab] = useState<ReferenceTab>('raw')
  const [rawEntries, setRawEntries] = useState<RawHtmlEntry[]>([])
  const [rawLoading, setRawLoading] = useState(false)

  // TTS, Anki mappings & runtime config synced on startup and config hot-reload
  const [ttsEnabled, setTtsEnabled] = useState(true)
  const [ttsEngine, setTtsEngine] = useState('edge_tts')
  const [ttsVoices, setTtsVoices] = useState<Record<string, string>>({})
  const [runtimeDefaultLang, setRuntimeDefaultLang] = useState('en')
  const [ankiMappings, setAnkiMappings] = useState<
    NonNullable<NonNullable<SanitizedAppConfig['anki']>['mappings']>
  >({})
  const [enabledDictCounts, setEnabledDictCounts] = useState<Record<string, number> | null>(null)
  const [demoWordsByLang, setDemoWordsByLang] = useState<Record<string, string[]>>({})

  // Rollback snapshots for reversing selected_fields when user toggles off an on_demand module
  const onDemandRollbackRef = useRef<Record<string, Record<string, OnDemandRollbackSnapshot>>>({})

  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [generatingExamples, setGeneratingExamples] = useState(false)
  const [synthesizingWordTts, setSynthesizingWordTts] = useState(false)
  const [cloningProposal, setCloningProposal] = useState(false)
  const [enrichingDictId, setEnrichingDictId] = useState<string | null>(null)
  const [selectingExampleId, setSelectingExampleId] = useState<string | null>(null)
  const [playingTarget, setPlayingTarget] = useState<string | null>(null)
  const [toast, setToast] = useState<{
    kind: 'info' | 'warn' | 'error'
    text: string
    actionLabel?: string
    actionHref?: string
    actionDownload?: string
  } | null>(null)

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const currentIndex = useMemo(() => {
    if (!activeProposalId) return -1
    return queue.findIndex((p) => p.proposal_id === activeProposalId)
  }, [activeProposalId, queue])

  const currentProposal = currentIndex >= 0 ? queue[currentIndex] : null

  const siblingCardInfo = useMemo(() => {
    if (!currentProposal) return { index: 1, total: 1 }
    const normHw = currentProposal.selected_fields.headword.trim().toLowerCase()
    const normLang = currentProposal.lang.trim().toLowerCase()
    const matches = queue.filter(
      (item) =>
        item.lang.trim().toLowerCase() === normLang &&
        item.selected_fields.headword.trim().toLowerCase() === normHw,
    )
    const idx = matches.findIndex((item) => item.proposal_id === currentProposal.proposal_id)
    return { index: idx >= 0 ? idx + 1 : 1, total: Math.max(1, matches.length) }
  }, [currentProposal, queue])

  const approvedCount = useMemo(
    () => queue.filter((p) => p.status === 'APPROVED').length,
    [queue],
  )
  const reviewableCount = useMemo(
    () => queue.filter((p) => isReviewableStatus(p.status)).length,
    [queue],
  )

  // Synchronize default panel open/close when crossing responsive breakpoints
  useEffect(() => {
    if (viewportTier === 'wide') {
      setLeftPaneOpen(true)
      setRightPaneOpen(true)
    } else if (viewportTier === 'medium') {
      setLeftPaneOpen(false)
      setRightPaneOpen(true)
    } else {
      setLeftPaneOpen(false)
      setRightPaneOpen(false)
    }
  }, [viewportTier])

  const showToast = useCallback(
    (
      text: string,
      kind: 'info' | 'warn' | 'error' = 'info',
      action?: { label: string; href: string; download?: string },
    ) => {
      setToast({
        kind,
        text,
        actionLabel: action?.label,
        actionHref: action?.href,
        actionDownload: action?.download,
      })
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current)
      }
      toastTimerRef.current = window.setTimeout(() => setToast(null), action ? 8500 : 4200)
    },
    [],
  )

  const playAudioUri = useCallback(
    (uri: string | null | undefined, targetKey: string, fallbackText?: string, lang?: string) => {
      if (!uri) return
      if (audioRef.current) {
        audioRef.current.pause()
        audioRef.current = null
      }
      const audio = new Audio(mediaStreamUrl(uri, fallbackText, lang))
      audioRef.current = audio
      setPlayingTarget(targetKey)
      audio.onended = () => setPlayingTarget((prev) => (prev === targetKey ? null : prev))
      audio.onerror = () => setPlayingTarget((prev) => (prev === targetKey ? null : prev))
      audio.play().catch(() => {
        setPlayingTarget((prev) => (prev === targetKey ? null : prev))
      })
    },
    [],
  )

  const refreshTtsConfig = useCallback(async () => {
    try {
      const cfg = await api.getConfig()
      if (cfg.tts?.enabled !== undefined) setTtsEnabled(Boolean(cfg.tts.enabled))
      if (cfg.tts?.default_engine) setTtsEngine(cfg.tts.default_engine)
      if (cfg.tts?.voices) setTtsVoices(cfg.tts.voices)
      if (cfg.storage?.snapshot_export_dir) {
        setSnapshotExportDir(cfg.storage.snapshot_export_dir)
      }
      if (cfg.runtime?.default_lang) {
        setRuntimeDefaultLang(cfg.runtime.default_lang)
      }
      if (cfg.anki?.delivery_mode) {
        setDeliveryMode(cfg.anki.delivery_mode)
      }
      if (cfg.auth?.enabled !== undefined) {
        setAuthRequired(Boolean(cfg.auth.enabled))
      }
      setAnkiMappings(cfg.anki?.mappings ?? {})
      const counts: Record<string, number> = {}
      const demoMap: Record<string, string[]> = {}
      for (const [langCode, group] of Object.entries(cfg.dictionaries ?? {})) {
        const normLang = langCode.trim().toLowerCase()
        const sources = Array.isArray(group?.sources) ? group.sources : []
        const enabledSources = sources.filter((s) => s.enabled !== false)
        counts[normLang] = enabledSources.length
        for (const src of enabledSources) {
          const demoList = BUILTIN_DEMO_WORDS[src.id]
          if (demoList) {
            demoMap[normLang] = demoList
          }
        }
      }
      setEnabledDictCounts(counts)
      setDemoWordsByLang(demoMap)
    } catch {
      // Non-fatal fallback to defaults
    }
  }, [])

  const refreshAnkiStatus = useCallback(async (force = false): Promise<AnkiStatus | null> => {
    try {
      const status = await api.getAnkiStatus(force)
      setAnkiStatus(status)
      const nextMode = status.configured_mode ?? status.delivery_mode
      if (nextMode) {
        setDeliveryMode(nextMode)
      }
      return status
    } catch {
      const fallback: AnkiStatus = {
        online: false,
        connect_url: 'http://127.0.0.1:8765',
        error_code: 'E-ANKI-OFF',
        message: 'AnkiConnect 未连接',
      }
      setAnkiStatus(fallback)
      return null
    }
  }, [])

  const handleDeliveryChannelChange = useCallback(
    (nextChannel: 'ankiconnect' | 'apkg') => {
      showToast(
        nextChannel === 'ankiconnect'
          ? '已检测到桌面 Anki，已切换为直推通道'
          : '未检测到桌面 Anki，已自动切换为 APKG 导出通道',
      )
    },
    [showToast],
  )

  const delivery = useDeliveryChannel({
    ankiStatus,
    configuredMode: deliveryMode,
    enabled: authChecked && (!authRequired || authenticated),
    onRefresh: refreshAnkiStatus,
    onChannelChange: handleDeliveryChannelChange,
  })

  const refreshQueue = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.listProposals()
      const batchItems = res.items.filter((p) => p.status !== 'SYNCED')
      setQueue(batchItems)
      setActiveProposalId((prevId) => {
        if (prevId && batchItems.some((p) => p.proposal_id === prevId)) {
          return prevId
        }
        const firstReviewable = batchItems.find((p) => isReviewableStatus(p.status))
        return firstReviewable ? firstReviewable.proposal_id : null
      })
    } catch (err) {
      showToast(err instanceof Error ? err.message : '队列加载失败', 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthRequired(true)
      setAuthenticated(false)
    })
    return () => setUnauthorizedHandler(null)
  }, [])

  useEffect(() => {
    let cancelled = false
    api
      .getAuthStatus()
      .then((st) => {
        if (cancelled) return
        setAuthRequired(st.auth_required)
        setAuthenticated(st.authenticated)
        setAuthChecked(true)
      })
      .catch(() => {
        if (cancelled) return
        setAuthChecked(true)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!authChecked) return
    if (authRequired && !authenticated) {
      setLoading(false)
      return
    }
    void refreshQueue()
    void refreshAnkiStatus()
    void refreshTtsConfig()
  }, [authChecked, authRequired, authenticated, refreshQueue, refreshAnkiStatus, refreshTtsConfig])

  const currentLangAnkiMapping = useMemo(() => {
    const langKey = (currentProposal?.lang || runtimeDefaultLang || 'en').trim().toLowerCase()
    return ankiMappings[langKey] ?? null
  }, [ankiMappings, currentProposal?.lang, runtimeDefaultLang])

  const hasEnabledDictForLang = useMemo(() => {
    if (enabledDictCounts === null) return true
    const langKey = (currentProposal?.lang || runtimeDefaultLang || 'en').trim().toLowerCase()
    return (enabledDictCounts[langKey] ?? 0) > 0
  }, [enabledDictCounts, currentProposal?.lang, runtimeDefaultLang])

  const templateMapsPos = useMemo(() => {
    const fields = currentLangAnkiMapping?.fields
    if (!fields) return false
    return Object.values(fields).some((tpl) => /\bselected_fields\.pos\b/.test(tpl))
  }, [currentLangAnkiMapping])

  const resolvedExtraFields = useMemo<ResolvedExtraFieldItem[]>(() => {
    const rawList = currentLangAnkiMapping?.editable_extra_fields ?? []
    if (rawList.length === 0) return []
    const updatableSet = new Set(currentLangAnkiMapping?.reloom_updatable_fields ?? [])
    const reloomOrigExtra =
      currentProposal?.mode === 'reloom' &&
      currentProposal.selected_fields.extra &&
      typeof currentProposal.selected_fields.extra === 'object' &&
      typeof currentProposal.selected_fields.extra.reloom_original === 'object' &&
      currentProposal.selected_fields.extra.reloom_original !== null
        ? ((
            currentProposal.selected_fields.extra.reloom_original as {
              extra?: Record<string, string>
            }
          ).extra ?? {})
        : {}

    return rawList.map((cfg) => {
      const ankiField = resolveAnkiFieldForExtraKey(
        currentLangAnkiMapping?.fields,
        cfg.key,
        cfg.anki_field,
      )
      const reloomUpdatable = Boolean(ankiField && updatableSet.has(ankiField))
      const originalValue =
        currentProposal?.mode === 'reloom' &&
        Object.prototype.hasOwnProperty.call(reloomOrigExtra, cfg.key)
          ? String(reloomOrigExtra[cfg.key] ?? '')
          : undefined
      return {
        key: cfg.key,
        label: cfg.label || cfg.key,
        multiline: cfg.multiline,
        placeholder: cfg.placeholder ?? '',
        ankiField,
        reloomUpdatable,
        originalValue,
      }
    })
  }, [currentLangAnkiMapping, currentProposal])

  useEffect(() => {
    setIncludePosPrefix(!templateMapsPos)
  }, [templateMapsPos, currentProposal?.lang])

  // Sync extraDrafts cleanly when switching proposal or hot-reloading editable_extra_fields config
  const extraFieldKeysSig = useMemo(
    () => resolvedExtraFields.map((f) => f.key).join('|'),
    [resolvedExtraFields],
  )
  const lastExtraProposalIdRef = useRef<string | null>(null)

  useEffect(() => {
    if (!currentProposal || resolvedExtraFields.length === 0) {
      lastExtraProposalIdRef.current = currentProposal?.proposal_id ?? null
      dirtyExtraKeysRef.current.clear()
      setExtraDrafts({})
      return
    }
    const isNewProposal = lastExtraProposalIdRef.current !== currentProposal.proposal_id
    lastExtraProposalIdRef.current = currentProposal.proposal_id
    if (isNewProposal) {
      dirtyExtraKeysRef.current.clear()
    }
    const storedExtra = currentProposal.selected_fields.extra ?? {}
    setExtraDrafts((prev) => {
      const next: Record<string, string> = {}
      for (const field of resolvedExtraFields) {
        if (!isNewProposal && dirtyExtraKeysRef.current.has(field.key) && field.key in prev) {
          next[field.key] = prev[field.key]
          continue
        }
        if (
          Object.prototype.hasOwnProperty.call(storedExtra, field.key) &&
          storedExtra[field.key] !== null &&
          storedExtra[field.key] !== undefined
        ) {
          next[field.key] = String(storedExtra[field.key])
        } else if (currentProposal.mode === 'create') {
          if (field.key === 'notes') {
            const rawNotes = currentProposal.raw_row?.notes
            next[field.key] =
              rawNotes !== null && rawNotes !== undefined && String(rawNotes).trim() !== ''
                ? String(rawNotes)
                : (currentProposal.context_hint ?? '')
          } else {
            const rawCol = currentProposal.raw_row?.[field.key]
            next[field.key] =
              rawCol !== null && rawCol !== undefined ? String(rawCol) : ''
          }
        } else {
          next[field.key] = ''
        }
      }
      return next
    })
  }, [currentProposal?.proposal_id, extraFieldKeysSig])

  // Fast-path enrich when current proposal is still PENDING + subscribe SSE slow updates
  useEffect(() => {
    if (!currentProposal) {
      setIpaDraft('')
      setPosDraft('')
      setDefinitionDraft('')
      setRawEntries([])
      return
    }
    const pid = currentProposal.proposal_id
    setIpaDraft(currentProposal.selected_fields.ipa)
    setPosDraft(currentProposal.selected_fields.pos ?? '')
    setDefinitionDraft(currentProposal.selected_fields.definition)
    setDefinitionError(false)
    setExamplePage(0)
    setSelectedSenseKeys([])
    setHasSelectedSenses(false)
    setOnlySenseMatchedExamples(false)

    if (currentProposal.parser_trace.open_raw_html) {
      setRightPaneOpen(true)
      setReferenceTab('raw')
    }

    let cancelled = false
    if (currentProposal.status === 'PENDING') {
      api
        .getProposal(pid)
        .then((enriched) => {
          if (cancelled) return
          setQueue((prev) => prev.map((item) => (item.proposal_id === pid ? enriched : item)))
          setIpaDraft(enriched.selected_fields.ipa)
          setPosDraft(enriched.selected_fields.pos ?? '')
          setDefinitionDraft(enriched.selected_fields.definition)
          if (enriched.parser_trace.open_raw_html) {
            setRightPaneOpen(true)
            setReferenceTab('raw')
          }
        })
        .catch(() => {
          // Non-fatal
        })
    }

    const unsubscribe = subscribeProposalStream(pid, (updated) => {
      if (cancelled) return
      setQueue((prev) => prev.map((item) => (item.proposal_id === pid ? updated : item)))
      if (updated.parser_trace.open_raw_html) {
        setRightPaneOpen(true)
        setReferenceTab('raw')
      }
    })

    return () => {
      cancelled = true
      unsubscribe()
    }
  }, [currentProposal?.proposal_id])

  // Load raw HTML whenever the right pane is open & current proposal changes
  const refreshRawHtmlFor = useCallback((proposalId: string) => {
    setRawLoading(true)
    return api
      .getRawHtml(proposalId)
      .then((res) => {
        setRawEntries(res.entries)
      })
      .catch(() => {
        setRawEntries([])
      })
      .finally(() => {
        setRawLoading(false)
      })
  }, [])

  useEffect(() => {
    if (!rightPaneOpen || !currentProposal) return
    let cancelled = false
    setRawLoading(true)
    api
      .getRawHtml(currentProposal.proposal_id)
      .then((res) => {
        if (!cancelled) setRawEntries(res.entries)
      })
      .catch(() => {
        if (!cancelled) setRawEntries([])
      })
      .finally(() => {
        if (!cancelled) setRawLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [rightPaneOpen, currentProposal?.proposal_id])

  const patchCurrent = useCallback(
    async (patch: Parameters<typeof api.patchProposal>[1]) => {
      if (!currentProposal) return null
      const updated = await api.patchProposal(currentProposal.proposal_id, patch)
      setQueue((prev) =>
        prev.map((item) => (item.proposal_id === updated.proposal_id ? updated : item)),
      )
      return updated
    },
    [currentProposal],
  )

  // Deterministic ordered dictionary IDs for color-coding across Center & Right panes
  const orderedSourceIds = useMemo(() => {
    if (!currentProposal) return []
    const ids: string[] = []
    const push = (id?: string | null) => {
      if (!id || id === 'llm_generated') return
      if (!ids.includes(id)) ids.push(id)
    }
    for (const sid of currentProposal.parser_trace.sources_used ?? []) push(sid)
    for (const p of currentProposal.candidates.pronunciations) push(p.source_dict || p.source)
    for (const d of currentProposal.candidates.definition_items ?? []) push(d.source_dict || d.source)
    for (const e of currentProposal.candidates.examples) push(e.source_dict || e.source)
    for (const r of currentProposal.raw_html_refs) push(r.dict_id)
    for (const d of currentProposal.available_on_demand_dicts ?? []) push(d.id)
    return ids
  }, [currentProposal])

  // Persistent per-dict on-demand module toggles backed directly by backend parser_trace.on_demand_fields
  const currentOnDemandState = useMemo(() => {
    if (!currentProposal) return {}
    const persistedMap = currentProposal.parser_trace.on_demand_fields ?? {}
    const merged: Record<string, OnDemandDictModuleState> = {}
    for (const opt of currentProposal.available_on_demand_dicts ?? []) {
      const fields = persistedMap[opt.id]
      if (Array.isArray(fields)) {
        merged[opt.id] = {
          pronunciations: fields.includes('pronunciations'),
          definitions: fields.includes('definitions'),
          examples: fields.includes('examples'),
        }
      } else {
        merged[opt.id] = {
          pronunciations: opt.triggered,
          definitions: opt.triggered,
          examples: opt.triggered,
        }
      }
    }
    return merged
  }, [currentProposal])

  const displayedPronunciations = useMemo(() => {
    if (!currentProposal) return []
    return currentProposal.candidates.pronunciations
  }, [currentProposal])

  const exampleCountBySenseKey = useMemo(() => {
    const counts: Record<string, number> = {}
    if (!currentProposal) return counts
    for (const ex of currentProposal.candidates.examples) {
      const key = ex.sense_key?.trim()
      if (key) {
        counts[key] = (counts[key] ?? 0) + 1
      }
    }
    return counts
  }, [currentProposal])

  const linkedExamplesResult = useMemo(() => {
    if (!currentProposal) {
      return {
        examples: [] as ExampleCandidate[],
        matchedIds: new Set<string>(),
        matchedCount: 0,
        fallbackToAll: false,
      }
    }
    const baseOrdered = orderExamples(currentProposal.candidates.examples, exampleSortMode)
    const senseSet = new Set(selectedSenseKeys)
    return applySenseExampleLinkage(baseOrdered, senseSet, onlySenseMatchedExamples)
  }, [currentProposal, exampleSortMode, onlySenseMatchedExamples, selectedSenseKeys])

  const displayedExamples = linkedExamplesResult.examples

  const handleSelectedDefinitionItemsChange = useCallback(
    (items: NormalizedDefinitionItem[]) => {
      const nextHasSelected = items.length > 0
      setHasSelectedSenses((prev) => (prev === nextHasSelected ? prev : nextHasSelected))
      const nextKeys: string[] = []
      for (const item of items) {
        if (item.senseKey && !nextKeys.includes(item.senseKey)) {
          nextKeys.push(item.senseKey)
        }
      }
      setSelectedSenseKeys((prev) => {
        if (prev.length === nextKeys.length && prev.every((k, idx) => k === nextKeys[idx])) {
          return prev
        }
        if (nextKeys.length > 0) {
          setExamplePage(0)
        }
        return nextKeys
      })
    },
    [],
  )

  const handleApplyStructuredDefinition = useCallback(
    (nextText: string) => {
      setDefinitionDraft(nextText)
      if (definitionError && nextText.trim()) setDefinitionError(false)
      void patchCurrent({ definition: nextText }).catch(() => {
        // Saved again on blur/approve
      })
    },
    [definitionError, patchCurrent],
  )

  const handleDefinitionBlur = useCallback(async () => {
    if (!currentProposal) return
    if (definitionDraft === currentProposal.selected_fields.definition) return
    try {
      await patchCurrent({ definition: definitionDraft })
    } catch {
      // Saved again before approve
    }
  }, [currentProposal, definitionDraft, patchCurrent])

  const handleIpaBlur = useCallback(async () => {
    if (!currentProposal) return
    if (ipaDraft === currentProposal.selected_fields.ipa) return
    try {
      await patchCurrent({ ipa: ipaDraft })
    } catch {
      // Saved again before approve
    }
  }, [currentProposal, ipaDraft, patchCurrent])

  const handlePosBlur = useCallback(async () => {
    if (!currentProposal) return
    if (posDraft === (currentProposal.selected_fields.pos ?? '')) return
    try {
      await patchCurrent({ pos: posDraft })
    } catch {
      // Saved again before approve
    }
  }, [currentProposal, patchCurrent, posDraft])

  const handleAutoSyncPos = useCallback(
    (nextPos: string) => {
      setPosDraft(nextPos)
      void patchCurrent({ pos: nextPos }).catch(() => {
        // Saved again on blur/approve
      })
    },
    [patchCurrent],
  )

  const handleExtraFieldChange = useCallback((key: string, val: string) => {
    dirtyExtraKeysRef.current.add(key)
    setExtraDrafts((prev) => ({ ...prev, [key]: val }))
  }, [])

  const handleExtraFieldBlur = useCallback(
    async (key: string) => {
      if (!currentProposal || !dirtyExtraKeysRef.current.has(key)) return
      const nextVal = extraDrafts[key] ?? ''
      try {
        await patchCurrent({ extra: { [key]: nextVal } })
        dirtyExtraKeysRef.current.delete(key)
      } catch {
        // Flushed again before approve
      }
    },
    [currentProposal, extraDrafts, patchCurrent],
  )

  const handleRestoreReloomExtraField = useCallback(
    async (key: string) => {
      if (!currentProposal || currentProposal.mode !== 'reloom') return
      const target = resolvedExtraFields.find((f) => f.key === key)
      if (!target || target.originalValue === undefined) return
      const origVal = target.originalValue
      setExtraDrafts((prev) => ({ ...prev, [key]: origVal }))
      dirtyExtraKeysRef.current.delete(key)
      try {
        await patchCurrent({ extra: { [key]: origVal } })
        showToast(`已恢复原卡「${target.label}」内容`)
      } catch (err) {
        showToast(err instanceof Error ? err.message : '恢复原卡字段失败', 'error')
      }
    },
    [currentProposal, patchCurrent, resolvedExtraFields, showToast],
  )

  const handleSelectIpaOnly = useCallback(
    async (ipaValue: string) => {
      if (!currentProposal) return
      setIpaDraft(ipaValue)
      try {
        await patchCurrent({ ipa: ipaValue })
      } catch (err) {
        showToast(err instanceof Error ? err.message : '切换音标失败', 'error')
      }
    },
    [currentProposal, patchCurrent, showToast],
  )

  const handleSelectPronunciation = useCallback(
    async (pron: PronunciationCandidate) => {
      if (!currentProposal) return
      try {
        // If candidate has no audio_uri (e.g. text-only IPA), only update ipa so existing word audio is preserved
        const patch: Parameters<typeof api.patchProposal>[1] =
          pron.audio_uri !== null
            ? {
                ...(pron.value ? { ipa: pron.value } : {}),
                word_audio_uri: pron.audio_uri,
              }
            : { ipa: pron.value }
        const updated = await patchCurrent(patch)
        if (updated) {
          setIpaDraft(updated.selected_fields.ipa)
        }
        if (pron.audio_uri && updated?.selected_fields.word_audio_uri) {
          playAudioUri(
            updated.selected_fields.word_audio_uri,
            'word',
            updated.selected_fields.headword,
            updated.lang,
          )
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '切换音标失败', 'error')
      }
    },
    [currentProposal, patchCurrent, playAudioUri, showToast],
  )

  const handlePlayWordAudio = useCallback(() => {
    if (!currentProposal) return
    const uri = currentProposal.selected_fields.word_audio_uri
    if (!uri) {
      showToast('当前词条暂无单词音频，可点击「合成单词 TTS」生成', 'warn')
      return
    }
    playAudioUri(uri, 'word', currentProposal.selected_fields.headword, currentProposal.lang)
  }, [currentProposal, playAudioUri, showToast])

  const handleSynthesizeWordTts = useCallback(async () => {
    if (!currentProposal || synthesizingWordTts) return
    const word = currentProposal.selected_fields.headword.trim()
    if (!word) return
    setSynthesizingWordTts(true)
    try {
      const voice = ttsVoices[currentProposal.lang] || (currentProposal.lang === 'ja' ? 'ja-JP-NanamiNeural' : 'en-GB-SoniaNeural')
      const res = await api.previewTts({
        text: word,
        lang: currentProposal.lang,
        voice,
      })
      const updated = await patchCurrent({ word_audio_uri: res.audio_uri })
      const finalUri = updated?.selected_fields.word_audio_uri || res.audio_uri
      playAudioUri(finalUri, 'word', word, currentProposal.lang)
      showToast('已合成并应用单词 TTS 读音')
    } catch (err) {
      showToast(err instanceof Error ? err.message : '合成单词 TTS 失败', 'error')
    } finally {
      setSynthesizingWordTts(false)
    }
  }, [currentProposal, patchCurrent, playAudioUri, showToast, synthesizingWordTts, ttsVoices])

  const handleClearWordTts = useCallback(async () => {
    if (!currentProposal) return
    try {
      await patchCurrent({ word_audio_uri: '' })
      showToast('已清除单词 TTS 读音')
    } catch (err) {
      showToast(err instanceof Error ? err.message : '清除单词 TTS 失败', 'error')
    }
  }, [currentProposal, patchCurrent, showToast])

  const handleForceRefreshAnkiStatus = useCallback(async () => {
    await refreshAnkiStatus(true)
  }, [refreshAnkiStatus])

  const handleRestoreReloomPronunciation = useCallback(async () => {
    if (!currentProposal || currentProposal.mode !== 'reloom') return
    const orig = currentProposal.selected_fields.extra?.reloom_original as
      | { ipa?: string; word_audio_uri?: string | null }
      | undefined
    if (!orig) return
    try {
      const patch: Parameters<typeof api.patchProposal>[1] = {
        word_audio_uri: orig.word_audio_uri ?? '',
      }
      if (typeof orig.ipa === 'string' && orig.ipa.trim()) {
        patch.ipa = orig.ipa
      }
      const updated = await patchCurrent(patch)
      if (updated) {
        setIpaDraft(updated.selected_fields.ipa)
      }
      if (orig.word_audio_uri) {
        playAudioUri(
          orig.word_audio_uri,
          'word',
          currentProposal.selected_fields.headword,
          currentProposal.lang,
        )
      }
      showToast('已恢复原卡单词发音（保持原样）')
    } catch (err) {
      showToast(err instanceof Error ? err.message : '恢复原卡发音失败', 'error')
    }
  }, [currentProposal, patchCurrent, playAudioUri, showToast])

  const handleRestoreReloomExample = useCallback(async () => {
    if (!currentProposal || currentProposal.mode !== 'reloom') return
    const orig = currentProposal.selected_fields.extra?.reloom_original as
      | {
          example_text?: string
          example_translation?: string
          example_audio_uri?: string | null
        }
      | undefined
    if (!orig) return
    try {
      const updated = await patchCurrent({
        example_text: orig.example_text ?? '',
        example_translation: orig.example_translation ?? '',
        example_audio_uri: orig.example_audio_uri ?? '',
      })
      if (updated?.selected_fields.example_audio_uri) {
        playAudioUri(
          updated.selected_fields.example_audio_uri,
          'reloom-original-example',
          updated.selected_fields.example_text,
          updated.lang,
        )
      }
      showToast('已恢复原卡例句与原音频（保持原样）')
    } catch (err) {
      showToast(err instanceof Error ? err.message : '恢复原卡例句失败', 'error')
    }
  }, [currentProposal, patchCurrent, playAudioUri, showToast])

  const handleSelectExample = useCallback(
    async (ex: ExampleCandidate) => {
      if (!currentProposal) return
      setSelectingExampleId(ex.id)
      try {
        const updated = await patchCurrent({ example_id: ex.id })
        const audioUri = updated?.selected_fields.example_audio_uri
        if (audioUri) {
          playAudioUri(audioUri, ex.id, ex.text, currentProposal.lang)
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '选择例句失败', 'error')
      } finally {
        setSelectingExampleId(null)
      }
    },
    [currentProposal, patchCurrent, playAudioUri, showToast],
  )

  const handlePreviewCustomTts = useCallback(
    async (text: string, voice: string) => {
      if (!currentProposal || !text.trim()) return
      try {
        const res = await api.previewTts({
          text: text.trim(),
          lang: currentProposal.lang,
          voice,
        })
        playAudioUri(res.audio_uri, 'tts-preview', text.trim(), currentProposal.lang)
      } catch {
        const fallbackUri = buildClientTtsUri(ttsEngine, voice, text)
        playAudioUri(fallbackUri, 'tts-preview', text.trim(), currentProposal.lang)
      }
    },
    [currentProposal, playAudioUri, ttsEngine],
  )

  const handleApplyCustomExample = useCallback(
    async (payload: {
      candidateId?: string
      text: string
      translation: string
      voice: string
      audioUri: string
    }) => {
      if (!currentProposal) return
      try {
        let finalAudioUri = payload.audioUri
        try {
          const synth = await api.previewTts({
            text: payload.text,
            lang: currentProposal.lang,
            voice: payload.voice,
          })
          finalAudioUri = synth.audio_uri
        } catch {
          // Fallback to deterministic client URI if preview endpoint is unavailable
        }
        const updated = await patchCurrent({
          example_text: payload.text,
          example_translation: payload.translation,
          example_audio_uri: finalAudioUri,
          update_candidate_id: payload.candidateId,
        })
        if (updated?.selected_fields.example_audio_uri) {
          playAudioUri(
            updated.selected_fields.example_audio_uri,
            payload.candidateId || 'example',
            payload.text,
            currentProposal.lang,
          )
        }
        showToast(`已应用自定义例句（音色：${payload.voice}）`)
      } catch (err) {
        showToast(err instanceof Error ? err.message : '应用自定义例句失败', 'error')
      }
    },
    [currentProposal, patchCurrent, playAudioUri, showToast],
  )

  const handleReplayPrimary = useCallback(() => {
    if (!currentProposal) return
    if (currentProposal.selected_fields.example_audio_uri) {
      const matched = currentProposal.candidates.examples.find(
        (e) => e.text === currentProposal.selected_fields.example_text,
      )
      playAudioUri(
        currentProposal.selected_fields.example_audio_uri,
        matched?.id || 'example',
        currentProposal.selected_fields.example_text,
        currentProposal.lang,
      )
      return
    }
    handlePlayWordAudio()
  }, [currentProposal, handlePlayWordAudio, playAudioUri])

  const handleCloneProposal = useCallback(async () => {
    if (!currentProposal || cloningProposal) return
    const sourceId = currentProposal.proposal_id
    const headword = currentProposal.selected_fields.headword
    setCloningProposal(true)
    try {
      const cloned = await api.cloneProposal(sourceId, { reset_selection: true })
      setQueue((prev) => {
        const idx = prev.findIndex((item) => item.proposal_id === sourceId)
        if (idx < 0) return [...prev, cloned]
        const next = [...prev]
        next.splice(idx + 1, 0, cloned)
        return next
      })
      showToast(`已为「${headword}」拆出新卡并插入队列（紧随当前词后）`)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '拆新卡失败', 'error')
    } finally {
      setCloningProposal(false)
    }
  }, [cloningProposal, currentProposal, showToast])

  const handleGenerateExamples = useCallback(async () => {
    if (!currentProposal || generatingExamples) return
    setGeneratingExamples(true)
    try {
      const updated = await api.generateExamples(currentProposal.proposal_id)
      setQueue((prev) =>
        prev.map((item) => (item.proposal_id === updated.proposal_id ? updated : item)),
      )
      const nextCount = updated.candidates.examples.length
      const lastPage = Math.max(0, Math.ceil(nextCount / PAGE_SIZE) - 1)
      setExamplePage(lastPage)
      showToast('已生成 3 条新候选例句')
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'AI 造句失败', 'error')
    } finally {
      setGeneratingExamples(false)
    }
  }, [currentProposal, generatingExamples, showToast])

  // Update proposal status in-place and advance to next reviewable word in the batch
  const advanceToNextReviewable = useCallback((updatedProposal: CardProposal) => {
    setQueue((prev) => {
      const nextQueue = prev.map((item) =>
        item.proposal_id === updatedProposal.proposal_id ? updatedProposal : item,
      )
      const idx = nextQueue.findIndex((item) => item.proposal_id === updatedProposal.proposal_id)
      let nextTarget: CardProposal | undefined
      for (let i = idx + 1; i < nextQueue.length; i += 1) {
        if (isReviewableStatus(nextQueue[i].status)) {
          nextTarget = nextQueue[i]
          break
        }
      }
      if (!nextTarget) {
        for (let i = 0; i < idx; i += 1) {
          if (isReviewableStatus(nextQueue[i].status)) {
            nextTarget = nextQueue[i]
            break
          }
        }
      }
      setActiveProposalId(nextTarget ? nextTarget.proposal_id : null)
      return nextQueue
    })
  }, [])

  const handleApprove = useCallback(async () => {
    if (!currentProposal) return
    if (!definitionDraft.trim()) {
      setDefinitionError(true)
      showToast('释义不能为空，请补充后再确认', 'warn')
      return
    }
    setDefinitionError(false)
    const pid = currentProposal.proposal_id
    try {
      const pendingPatch: Parameters<typeof api.patchProposal>[1] = {}
      if (definitionDraft !== currentProposal.selected_fields.definition) {
        pendingPatch.definition = definitionDraft
      }
      if (ipaDraft !== currentProposal.selected_fields.ipa) {
        pendingPatch.ipa = ipaDraft
      }
      if (posDraft !== (currentProposal.selected_fields.pos ?? '')) {
        pendingPatch.pos = posDraft
      }
      if (dirtyExtraKeysRef.current.size > 0) {
        const extraPatch: Record<string, string> = {}
        for (const key of dirtyExtraKeysRef.current) {
          extraPatch[key] = extraDrafts[key] ?? ''
        }
        pendingPatch.extra = extraPatch
      }
      if (Object.keys(pendingPatch).length > 0) {
        await api.patchProposal(pid, pendingPatch)
        dirtyExtraKeysRef.current.clear()
      }
      const approved = await api.approveProposal(pid)
      advanceToNextReviewable(approved)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '确认失败', 'error')
    }
  }, [
    advanceToNextReviewable,
    currentProposal,
    definitionDraft,
    extraDrafts,
    ipaDraft,
    posDraft,
    showToast,
  ])

  const handleSkip = useCallback(async () => {
    if (!currentProposal) return
    const pid = currentProposal.proposal_id
    try {
      const skipped = await api.skipProposal(pid)
      advanceToNextReviewable(skipped)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '跳过失败', 'error')
    }
  }, [advanceToNextReviewable, currentProposal, showToast])

  const handleDeleteProposal = useCallback(
    async (proposalId: string) => {
      try {
        await api.deleteProposal(proposalId)
        setQueue((prev) => {
          const idx = prev.findIndex((p) => p.proposal_id === proposalId)
          const next = prev.filter((p) => p.proposal_id !== proposalId)
          setActiveProposalId((curr) => {
            if (curr !== proposalId) return curr
            if (next.length === 0) return null
            const candidate = next[Math.min(Math.max(0, idx), next.length - 1)]
            return candidate?.proposal_id ?? null
          })
          return next
        })
        showToast('已从队列移出该词条')
      } catch (err) {
        showToast(err instanceof Error ? err.message : '删除词条失败', 'error')
      }
    },
    [showToast],
  )

  const handleClearSkipped = useCallback(async () => {
    try {
      const res = await api.clearProposalsByStatus('SKIPPED')
      setQueue((prev) => {
        const next = prev.filter((p) => p.status !== 'SKIPPED')
        setActiveProposalId((curr) => {
          if (curr && next.some((p) => p.proposal_id === curr)) return curr
          const firstReviewable = next.find((p) => isReviewableStatus(p.status))
          return firstReviewable ? firstReviewable.proposal_id : null
        })
        return next
      })
      showToast(`已清理 ${res.deleted_count} 条已跳过词条`)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '清理已跳过词条失败', 'error')
    }
  }, [showToast])

  const handleJumpProposal = useCallback(
    (delta: -1 | 1) => {
      if (queue.length === 0) return
      if (currentIndex < 0) {
        const fallback = delta < 0 ? queue[queue.length - 1] : queue[0]
        setActiveProposalId(fallback.proposal_id)
        return
      }
      const nextIdx = Math.max(0, Math.min(queue.length - 1, currentIndex + delta))
      if (nextIdx !== currentIndex) {
        setActiveProposalId(queue[nextIdx].proposal_id)
      }
    },
    [currentIndex, queue],
  )

  const handleImported = useCallback(
    async (summary: IntakeSummary) => {
      const isWarn =
        summary.skipped_duplicate_count > 0 || (summary.duplicate_warning_count ?? 0) > 0
      showToast(summary.message, isWarn ? 'warn' : 'info')
      await refreshQueue()
    },
    [refreshQueue, showToast],
  )

  const handlePullFlagged = useCallback(async () => {
    setBusyAction('pull')
    try {
      const summary = await api.pullFlagged()
      showToast(summary.message || `已拉取 ${summary.imported_count} 张返工旧卡`)
      await refreshQueue()
      await refreshAnkiStatus()
    } catch (err) {
      showToast(err instanceof Error ? err.message : '拉取返工旗标失败', 'warn')
      await refreshAnkiStatus()
    } finally {
      setBusyAction(null)
    }
  }, [refreshAnkiStatus, refreshQueue, showToast])

  const handlePushAnki = useCallback(async () => {
    setBusyAction('push')
    try {
      if (delivery.isHybrid) {
        const latest = await refreshAnkiStatus(false)
        if (latest && latest.configured_mode === 'hybrid' && !latest.can_push) {
          showToast('桌面 Anki 当前不可达，已切换为 APKG 导出通道，请点击「导出 APKG」', 'warn')
          return
        }
      }
      const summary = await api.pushToAnki()
      showToast(
        summary.message,
        summary.failed_count > 0 || summary.error_code ? 'warn' : 'info',
      )
      await refreshQueue()
      await refreshAnkiStatus(true)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '推送至 Anki 失败', 'warn')
      await refreshAnkiStatus(true)
    } finally {
      setBusyAction(null)
    }
  }, [delivery.isHybrid, refreshAnkiStatus, refreshQueue, showToast])

  const handleExportApkg = useCallback(async () => {
    setBusyAction('apkg')
    try {
      const summary = await api.exportApkg()
      if (summary.card_count > 0 && summary.download_url) {
        const downloadHref = withMediaTicket(summary.download_url)
        const link = document.createElement('a')
        link.href = downloadHref
        link.download = summary.filename || 'ankiloom.apkg'
        document.body.appendChild(link)
        link.click()
        link.remove()
        showToast(
          summary.message,
          summary.skipped_reloom_count > 0 ? 'warn' : 'info',
          {
            label: '下载 .apkg',
            href: downloadHref,
            download: summary.filename || 'ankiloom.apkg',
          },
        )
      } else {
        showToast(summary.message || '当前没有可导出的已确认卡片', 'warn')
      }
      await refreshQueue()
    } catch (err) {
      showToast(err instanceof Error ? err.message : '导出 APKG 失败', 'error')
    } finally {
      setBusyAction(null)
    }
  }, [refreshQueue, showToast])

  const handleLogout = useCallback(async () => {
    try {
      await api.logout()
    } finally {
      setAuthenticated(false)
      setQueue([])
      setActiveProposalId(null)
    }
  }, [])

  const handleExportSnapshot = useCallback(
    async (customDir?: string) => {
      setBusyAction('snapshot')
      try {
        const res = await api.exportSnapshot(customDir)
        setSnapshotModalOpen(false)
        showToast(res.message || `快照已导出：${res.filename}`)
      } catch (err) {
        showToast(err instanceof Error ? err.message : '导出快照失败', 'warn')
      } finally {
        setBusyAction(null)
      }
    },
    [showToast],
  )

  const handleResolveConflict = useCallback(
    async (action: 'recreate' | 'skip' | 'update_whitelist') => {
      if (!currentProposal) return
      try {
        await api.resolveConflict(currentProposal.proposal_id, action)
        showToast('冲突已处理')
        await refreshQueue()
      } catch (err) {
        showToast(err instanceof Error ? err.message : '冲突处理失败', 'error')
      }
    },
    [currentProposal, refreshQueue, showToast],
  )

  // Persistent per-module On-Demand enrichment & rollback via POST / DELETE /enrich/{dict_id}
  const handleEnrichOnDemand = useCallback(
    async (dictId: string, scope: OnDemandModule | 'all' = 'all') => {
      if (!currentProposal || enrichingDictId) return
      const pid = currentProposal.proposal_id
      const dictMeta = currentProposal.available_on_demand_dicts?.find((d) => d.id === dictId)
      const dictLabel = dictMeta?.label || dictId

      const prevMod: OnDemandDictModuleState = currentOnDemandState[dictId] ?? {
        pronunciations: false,
        definitions: false,
        examples: false,
      }
      const availForDict = (currentProposal.parser_trace.on_demand_available_fields?.[dictId] ?? [
        'pronunciations',
        'definitions',
        'examples',
      ]) as OnDemandModule[]
      const targetModules: OnDemandModule[] = scope === 'all' ? availForDict : [scope]

      const isCurrentlyOn =
        scope === 'all'
          ? availForDict.some((m) => prevMod[m])
          : prevMod[scope]

      if (!onDemandRollbackRef.current[pid]) {
        onDemandRollbackRef.current[pid] = {}
      }
      if (!onDemandRollbackRef.current[pid][dictId]) {
        onDemandRollbackRef.current[pid][dictId] = {}
      }
      const snap = onDemandRollbackRef.current[pid][dictId]

      setEnrichingDictId(dictId)
      try {
        if (isCurrentlyOn) {
          // Persistent DELETE rollback
          const updated = await api.removeProposalOnDemandDict(
            pid,
            dictId,
            scope === 'all' ? undefined : targetModules,
          )
          setQueue((prev) => prev.map((item) => (item.proposal_id === pid ? updated : item)))

          const patchPayload: Parameters<typeof api.patchProposal>[1] = {}
          if (targetModules.includes('pronunciations')) {
            const selectedFromDict = currentProposal.candidates.pronunciations.some(
              (p) =>
                (p.source_dict || p.source) === dictId &&
                p.value === currentProposal.selected_fields.ipa &&
                (p.audio_uri ?? null) === (currentProposal.selected_fields.word_audio_uri ?? null),
            )
            if (selectedFromDict && snap.ipa !== undefined) {
              patchPayload.ipa = snap.ipa
              patchPayload.word_audio_uri = snap.word_audio_uri ?? ''
            }
          }

          if (targetModules.includes('definitions') && snap.appendedDefinitionBlock) {
            let nextDefDraft: string | null = null
            if (definitionDraft.includes(snap.appendedDefinitionBlock)) {
              nextDefDraft = definitionDraft
                .replace(`\n${snap.appendedDefinitionBlock}`, '')
                .replace(snap.appendedDefinitionBlock, '')
                .trim()
            } else if (snap.definitionBefore !== undefined) {
              nextDefDraft = snap.definitionBefore
            }
            if (nextDefDraft !== null) {
              setDefinitionDraft(nextDefDraft)
              patchPayload.definition = nextDefDraft
            }
          }

          if (targetModules.includes('examples')) {
            const selectedExFromDict = currentProposal.candidates.examples.some(
              (ex) =>
                (ex.source_dict || ex.source) === dictId &&
                ex.text === currentProposal.selected_fields.example_text,
            )
            if (selectedExFromDict && snap.example_text !== undefined) {
              patchPayload.example_text = snap.example_text
              patchPayload.example_translation = snap.example_translation ?? ''
              patchPayload.example_audio_uri = snap.example_audio_uri ?? ''
            }
          }

          if (Object.keys(patchPayload).length > 0) {
            try {
              await patchCurrent(patchPayload)
            } catch {
              // Non-fatal rollback sync
            }
          }
          if (rightPaneOpen) {
            void refreshRawHtmlFor(pid)
          }

          const scopeText =
            scope === 'all'
              ? '全部模块'
              : scope === 'pronunciations'
                ? '发音'
                : scope === 'definitions'
                  ? '释义'
                  : '例句'
          showToast(`已取消「${dictLabel}」的${scopeText}补充并回退`)
          return
        }

        // Snapshot before toggling ON
        if (targetModules.includes('pronunciations') && snap.ipa === undefined) {
          snap.ipa = currentProposal.selected_fields.ipa
          snap.word_audio_uri = currentProposal.selected_fields.word_audio_uri
        }
        if (targetModules.includes('examples') && snap.example_text === undefined) {
          snap.example_text = currentProposal.selected_fields.example_text
          snap.example_translation = currentProposal.selected_fields.example_translation
          snap.example_audio_uri = currentProposal.selected_fields.example_audio_uri
        }

        const enrichRes = await api.enrichProposalWithDict(
          pid,
          dictId,
          scope === 'all' ? undefined : targetModules,
        )
        setQueue((prev) =>
          prev.map((item) =>
            item.proposal_id === enrichRes.proposal.proposal_id ? enrichRes.proposal : item,
          ),
        )
        if (rightPaneOpen) {
          void refreshRawHtmlFor(pid)
        }

        if (enrichRes.added_count > 0) {
          const defHint =
            targetModules.includes('definitions') && enrichRes.added_definitions.length > 0
              ? '（新释义已加入「结构化义项候选」，未覆盖当前编辑框）'
              : '（再次点击可持久化撤回）'
          showToast(`已从「${enrichRes.dict_label}」补充 ${enrichRes.added_count} 条候选${defHint}`)
        } else {
          showToast(`「${enrichRes.dict_label}」未查到新的补充候选`, 'warn')
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '按需词典补充失败', 'error')
      } finally {
        setEnrichingDictId(null)
      }
    },
    [
      currentOnDemandState,
      currentProposal,
      definitionDraft,
      enrichingDictId,
      patchCurrent,
      refreshRawHtmlFor,
      rightPaneOpen,
      showToast,
    ],
  )

  const handleConfigReloaded = useCallback(
    async (message: string) => {
      showToast(message)
      setConfigRevision((v) => v + 1)
      await refreshAnkiStatus()
      await refreshTtsConfig()
      if (currentProposal) {
        try {
          const refreshed = await api.getProposal(currentProposal.proposal_id, {
            reaggregate: true,
          })
          setQueue((prev) =>
            prev.map((item) => (item.proposal_id === refreshed.proposal_id ? refreshed : item)),
          )
          if (rightPaneOpen) {
            void refreshRawHtmlFor(refreshed.proposal_id)
          }
        } catch {
          // Non-fatal
        }
      }
    },
    [currentProposal, refreshAnkiStatus, refreshRawHtmlFor, refreshTtsConfig, rightPaneOpen, showToast],
  )

  const handleToggleRawHtml = useCallback(() => {
    setRightPaneOpen((open) => {
      if (!open) {
        setReferenceTab('raw')
        return true
      }
      if (referenceTab !== 'raw') {
        setReferenceTab('raw')
        return true
      }
      return false
    })
  }, [referenceTab])

  const handleEnsureRawHtmlOpen = useCallback(() => {
    setReferenceTab('raw')
    setRightPaneOpen(true)
  }, [])

  const handleFocusAnkiPreview = useCallback(() => {
    setRightPaneOpen((open) => {
      if (!open) {
        setReferenceTab('preview')
        return true
      }
      if (referenceTab !== 'preview') {
        setReferenceTab('preview')
        return true
      }
      return viewportTier === 'narrow' ? false : true
    })
  }, [referenceTab, viewportTier])

  const authLocked = authChecked && authRequired && !authenticated

  const hotkeyHandlers = useMemo(
    () => ({
      disabled: intakeOpen || settingsDrawerOpen || snapshotModalOpen || apkgHistoryOpen || authLocked,
      onSelectExample: (localIdx: number) => {
        if (!currentProposal) return
        const totalPages = Math.max(1, Math.ceil(displayedExamples.length / PAGE_SIZE))
        const safePage = Math.min(examplePage, totalPages - 1)
        const target = displayedExamples[safePage * PAGE_SIZE + localIdx]
        if (target) void handleSelectExample(target)
      },
      onReplayPrimary: handleReplayPrimary,
      onReplayWord: handlePlayWordAudio,
      onToggleRawHtml: handleToggleRawHtml,
      onFocusAnkiPreview: handleFocusAnkiPreview,
      onToggleQueueRail: () => setLeftPaneOpen((v) => !v),
      onGenerateExamples: handleGenerateExamples,
      onApprove: handleApprove,
      onSkip: handleSkip,
      onEscape: () => {
        if (settingsDrawerOpen) {
          setSettingsDrawerOpen(false)
        } else if (intakeOpen) {
          setIntakeOpen(false)
        } else if (snapshotModalOpen) {
          setSnapshotModalOpen(false)
        } else if (apkgHistoryOpen) {
          setApkgHistoryOpen(false)
        } else if (viewportTier !== 'wide' && leftPaneOpen) {
          setLeftPaneOpen(false)
        } else if (viewportTier === 'narrow' && rightPaneOpen) {
          setRightPaneOpen(false)
        } else if (
          document.activeElement instanceof HTMLElement &&
          document.activeElement !== document.body
        ) {
          document.activeElement.blur()
        }
      },
      onPrevExamplePage: () => setExamplePage((p) => Math.max(0, p - 1)),
      onNextExamplePage: () => {
        if (!currentProposal) return
        const maxPage = Math.max(0, Math.ceil(displayedExamples.length / PAGE_SIZE) - 1)
        setExamplePage((p) => Math.min(maxPage, p + 1))
      },
      onPrevProposal: () => handleJumpProposal(-1),
      onNextProposal: () => handleJumpProposal(1),
    }),
    [
      apkgHistoryOpen,
      authLocked,
      currentProposal,
      displayedExamples,
      examplePage,
      handleApprove,
      handleFocusAnkiPreview,
      handleGenerateExamples,
      handleJumpProposal,
      handlePlayWordAudio,
      handleReplayPrimary,
      handleSelectExample,
      handleSkip,
      handleToggleRawHtml,
      intakeOpen,
      leftPaneOpen,
      rightPaneOpen,
      settingsDrawerOpen,
      snapshotModalOpen,
      viewportTier,
    ],
  )

  useHotkeys(hotkeyHandlers)

  const currentLangVoice =
    (currentProposal && ttsVoices[currentProposal.lang]) || ttsVoices.en || 'en-GB-SoniaNeural'

  return (
    <div className="h-dvh w-screen overflow-hidden flex flex-col bg-stone-50 dark:bg-stone-950 text-stone-900 dark:text-stone-100">
      <TopBar
        mode={currentProposal?.mode ?? 'create'}
        deliveryMode={delivery.configuredMode}
        deliveryChannel={delivery.channel}
        canPush={delivery.canPush}
        canExportApkg={delivery.canExportApkg}
        authEnabled={authRequired}
        currentIndex={currentIndex}
        queueTotal={queue.length}
        reviewableCount={reviewableCount}
        approvedCount={approvedCount}
        ankiStatus={ankiStatus}
        busyAction={busyAction}
        viewportTier={viewportTier}
        queueDrawerOpen={leftPaneOpen}
        rightPaneOpen={rightPaneOpen}
        isDark={isDark}
        onToggleQueueDrawer={() => setLeftPaneOpen((v) => !v)}
        onToggleRightPane={() => setRightPaneOpen((v) => !v)}
        onToggleTheme={toggleTheme}
        onOpenIntake={() => setIntakeOpen(true)}
        onPullFlagged={handlePullFlagged}
        onPushAnki={handlePushAnki}
        onExportApkg={() => void handleExportApkg()}
        onOpenApkgHistory={() => setApkgHistoryOpen(true)}
        onExportSnapshot={() => setSnapshotModalOpen(true)}
        onOpenSettings={() => setSettingsDrawerOpen(true)}
        onLogout={() => void handleLogout()}
      />

      {/* Responsive 3-Column Full-Viewport Workspace (Independent Scroll per Column) */}
      <div className="flex-1 min-h-0 flex overflow-hidden relative">
        {/* Left Column: Queue Rail (Docked & Collapsible >=1440px, Slide-Over Drawer <1440px) */}
        <QueueRail
          items={queue}
          activeProposalId={activeProposalId}
          variant={viewportTier === 'wide' ? 'docked' : 'drawer'}
          open={leftPaneOpen}
          onSelect={(pid) => setActiveProposalId(pid)}
          onDeleteItem={(pid) => void handleDeleteProposal(pid)}
          onClearSkipped={() => void handleClearSkipped()}
          onClose={() => setLeftPaneOpen(false)}
        />

        {/* Center Column: Core Assembly Workbench */}
        <ReviewStage
          proposal={currentProposal}
          deliveryChannel={delivery.channel}
          loading={loading}
          batchTotal={queue.length}
          approvedCount={approvedCount}
          ipaDraft={ipaDraft}
          posDraft={posDraft}
          definitionDraft={definitionDraft}
          definitionError={definitionError}
          templateMapsPos={templateMapsPos}
          includePosPrefix={includePosPrefix}
          extraFieldConfigs={resolvedExtraFields}
          extraDrafts={extraDrafts}
          examplePage={examplePage}
          exampleSortMode={exampleSortMode}
          displayedPronunciations={displayedPronunciations}
          displayedExamples={displayedExamples}
          exampleCountBySenseKey={exampleCountBySenseKey}
          hasSelectedSenses={hasSelectedSenses}
          matchedExampleIds={linkedExamplesResult.matchedIds}
          matchedExampleCount={linkedExamplesResult.matchedCount}
          onlySenseMatchedExamples={onlySenseMatchedExamples}
          senseFilterFallbackToAll={linkedExamplesResult.fallbackToAll}
          orderedSourceIds={orderedSourceIds}
          hasEnabledDictForLang={hasEnabledDictForLang}
          onDemandModuleState={currentOnDemandState}
          playingTarget={playingTarget}
          generatingExamples={generatingExamples}
          cloningProposal={cloningProposal}
          enrichingDictId={enrichingDictId}
          selectingExampleId={selectingExampleId}
          siblingCardInfo={siblingCardInfo}
          rightPaneOpen={rightPaneOpen}
          ttsEnabled={ttsEnabled}
          ttsEngine={ttsEngine}
          ttsDefaultVoice={currentLangVoice}
          synthesizingWordTts={synthesizingWordTts}
          onSynthesizeWordTts={handleSynthesizeWordTts}
          onClearWordTts={handleClearWordTts}
          onIpaChange={setIpaDraft}
          onIpaBlur={handleIpaBlur}
          onSelectIpaOnly={handleSelectIpaOnly}
          onPosChange={setPosDraft}
          onPosBlur={handlePosBlur}
          onAutoSyncPos={handleAutoSyncPos}
          onIncludePosPrefixChange={setIncludePosPrefix}
          onDefinitionChange={(val) => {
            setDefinitionDraft(val)
            if (definitionError && val.trim()) setDefinitionError(false)
          }}
          onDefinitionBlur={handleDefinitionBlur}
          onApplyStructuredDefinition={handleApplyStructuredDefinition}
          onExtraFieldChange={handleExtraFieldChange}
          onExtraFieldBlur={(key) => void handleExtraFieldBlur(key)}
          onRestoreReloomExtraField={(key) => void handleRestoreReloomExtraField(key)}
          onSelectedDefinitionItemsChange={handleSelectedDefinitionItemsChange}
          onToggleOnlySenseMatchedExamples={() => {
            setOnlySenseMatchedExamples((prev) => !prev)
            setExamplePage(0)
          }}
          onSelectPronunciation={handleSelectPronunciation}
          onPlayWordAudio={handlePlayWordAudio}
          onRestoreReloomPronunciation={() => void handleRestoreReloomPronunciation()}
          onRestoreReloomExample={() => void handleRestoreReloomExample()}
          onSelectExample={handleSelectExample}
          onReplayPrimary={handleReplayPrimary}
          onExamplePageChange={setExamplePage}
          onExampleSortModeChange={(mode) => {
            setExampleSortMode(mode)
            setExamplePage(0)
          }}
          onGenerateExamples={handleGenerateExamples}
          onCloneProposal={handleCloneProposal}
          onEnrichOnDemand={handleEnrichOnDemand}
          onPreviewCustomTts={(text, voice) => void handlePreviewCustomTts(text, voice)}
          onApplyCustomExample={handleApplyCustomExample}
          onToggleRightPane={handleToggleRawHtml}
          onEnsureRawHtmlOpen={handleEnsureRawHtmlOpen}
          onApprove={handleApprove}
          onSkip={handleSkip}
          onOpenIntake={() => setIntakeOpen(true)}
          onPushAnki={handlePushAnki}
          onExportApkg={() => void handleExportApkg()}
          onResolveConflict={handleResolveConflict}
        />

        {/* Right Column: Permanent Reference & Anki Live Preview (Docked >=1024px, Drawer <1024px) */}
        <ReferencePane
          proposal={currentProposal}
          ipaDraft={ipaDraft}
          posDraft={posDraft}
          definitionDraft={definitionDraft}
          extraDrafts={extraDrafts}
          rawEntries={rawEntries}
          rawLoading={rawLoading}
          activeTab={referenceTab}
          onTabChange={setReferenceTab}
          variant={viewportTier === 'narrow' ? 'drawer' : 'docked'}
          open={rightPaneOpen}
          isDark={isDark}
          configRevision={configRevision}
          playingTarget={playingTarget}
          orderedSourceIds={orderedSourceIds}
          onPlayWordAudio={handlePlayWordAudio}
          onReplayPrimary={handleReplayPrimary}
          onPlayVirtualUri={(uri, key, fallbackText) =>
            playAudioUri(uri, key, fallbackText, currentProposal?.lang)
          }
          onClose={() => setRightPaneOpen(false)}
        />
      </div>

      <SnapshotModal
        open={snapshotModalOpen}
        defaultExportDir={snapshotExportDir}
        busy={busyAction === 'snapshot'}
        onClose={() => setSnapshotModalOpen(false)}
        onConfirmExport={handleExportSnapshot}
      />

      <ApkgHistoryModal open={apkgHistoryOpen} onClose={() => setApkgHistoryOpen(false)} />

      <AuthGateOverlay
        open={authLocked}
        onUnlocked={() => {
          setAuthenticated(true)
          showToast('已解锁工作台')
        }}
      />

      <IntakeModal
        open={intakeOpen}
        defaultLang={currentProposal?.lang ?? runtimeDefaultLang}
        ankiOnline={delivery.channel === 'apkg' || delivery.ankiOnline}
        demoWordsByLang={demoWordsByLang}
        onRefreshAnkiStatus={handleForceRefreshAnkiStatus}
        onClose={() => setIntakeOpen(false)}
        onImported={handleImported}
      />

      <SettingsDrawer
        open={settingsDrawerOpen}
        activeLangHint={currentProposal?.lang}
        ankiStatus={ankiStatus}
        deliveryChannel={delivery.channel}
        onRefreshAnkiStatus={handleForceRefreshAnkiStatus}
        onClose={() => setSettingsDrawerOpen(false)}
        onConfigReloaded={handleConfigReloaded}
        onNotify={showToast}
      />

      {toast && (
        <div className="fixed bottom-16 lg:bottom-5 left-1/2 -translate-x-1/2 z-50 max-w-[92vw]">
          <div
            className={`rounded-lg px-4 py-2 text-xs font-medium shadow-lg border flex items-center gap-3 ${
              toast.kind === 'error'
                ? 'bg-red-600 text-white border-red-700'
                : toast.kind === 'warn'
                  ? 'bg-amber-50 dark:bg-amber-950 text-amber-900 dark:text-amber-100 border-amber-300 dark:border-amber-700'
                  : 'bg-stone-900 dark:bg-stone-100 text-white dark:text-stone-900 border-stone-800 dark:border-stone-300'
            }`}
          >
            <span>{toast.text}</span>
            {toast.actionHref && toast.actionLabel && (
              <a
                href={toast.actionHref}
                download={toast.actionDownload}
                className="shrink-0 underline underline-offset-2 font-semibold hover:opacity-80"
              >
                {toast.actionLabel}
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
