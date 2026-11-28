import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  Code2,
  Copy,
  GripVertical,
  Loader2,
  RefreshCw,
  Save,
  Sliders,
  Smartphone,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  type AnkiStatus,
  type ConfigValidationDetail,
  type DedupMode,
  type DeliveryChannel,
  type DeliveryModeSource,
  type DictionarySourceConfig,
  type HealthCheckReport,
  type HealthProbeItem,
  type LanguageDictionariesConfig,
  type ModuleKey,
  type ModuleMode,
  type SanitizedAppConfig,
} from '../api/client'
import { getVoicePresetItemsForLang } from '../utils/ttsPreview'

const CUSTOM_VOICE_OPTION = '__custom__'

const MODULE_TABS: { key: ModuleKey; label: string; short: string }[] = [
  { key: 'ipa', label: '音标 IPA', short: 'IPA' },
  { key: 'word_audio', label: '单词发音', short: '音' },
  { key: 'definition', label: '释义', short: '释' },
  { key: 'examples', label: '例句', short: '例' },
]

function moduleModeLabel(mode: ModuleMode): string {
  if (mode === 'always') return '自动'
  if (mode === 'on_demand') return '按需'
  if (mode === 'fallback') return '兜底'
  return '关闭'
}

function effectiveModuleMode(src: DictionarySourceConfig, mod: ModuleKey): ModuleMode {
  return src.module_modes?.[mod] ?? src.trigger_mode
}

interface SettingsDrawerProps {
  open: boolean
  activeLangHint?: string
  ankiStatus: AnkiStatus | null
  deliveryChannel: DeliveryChannel
  onRefreshAnkiStatus: () => Promise<unknown>
  onClose: () => void
  onConfigReloaded: (message: string) => void
  onNotify?: (message: string, kind?: 'info' | 'warn' | 'error') => void
}

function deliveryModeSourceLabel(source: DeliveryModeSource): { text: string; badgeClass: string } {
  if (source === 'env') {
    return {
      text: '.env / 环境变量锁定',
      badgeClass:
        'bg-amber-100 text-amber-800 border-amber-200 dark:bg-amber-950/70 dark:text-amber-300 dark:border-amber-800',
    }
  }
  if (source === 'yaml') {
    return {
      text: 'config.local.yaml',
      badgeClass:
        'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
    }
  }
  return {
    text: '内置默认',
    badgeClass:
      'bg-stone-100 text-stone-600 border-stone-200 dark:bg-stone-800 dark:text-stone-300 dark:border-stone-700',
  }
}

function tierBadgeClass(tier: string): string {
  if (tier === 'L1_JSON') {
    return 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800'
  }
  if (tier === 'L2_CSS') {
    return 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800'
  }
  return 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800'
}

function tierShortLabel(tier: string): string {
  if (tier === 'L1_JSON') return 'L1'
  if (tier === 'L2_CSS') return 'L2'
  return 'L3'
}

function probeDotClass(status: HealthProbeItem['status']): string {
  if (status === 'ok') return 'bg-emerald-500'
  if (status === 'warn') return 'bg-amber-400'
  return 'bg-red-500'
}

export function SettingsDrawer({
  open,
  activeLangHint,
  ankiStatus,
  deliveryChannel,
  onRefreshAnkiStatus,
  onClose,
  onConfigReloaded,
  onNotify,
}: SettingsDrawerProps) {
  const [activeTab, setActiveTab] = useState<'visual' | 'raw'>('visual')

  // Tab 1: Structured Config & Health Check
  const [configDraft, setConfigDraft] = useState<SanitizedAppConfig | null>(null)
  const [loadingConfig, setLoadingConfig] = useState(false)
  const [savingVisual, setSavingVisual] = useState(false)
  const [selectedLang, setSelectedLang] = useState<string>('en')
  const [selectedModule, setSelectedModule] = useState<ModuleKey>('ipa')
  const [dirtyPriorityLangs, setDirtyPriorityLangs] = useState<Set<string>>(new Set())
  const [dirtyAnkiLangs, setDirtyAnkiLangs] = useState<Set<string>>(new Set())
  const [probingDelivery, setProbingDelivery] = useState(false)
  const [copiedSnippet, setCopiedSnippet] = useState<'curl' | 'json' | null>(null)
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const [customVoiceMode, setCustomVoiceMode] = useState(false)

  const [checkingHealth, setCheckingHealth] = useState(false)
  const [healthReport, setHealthReport] = useState<HealthCheckReport | null>(null)
  const [visualError, setVisualError] = useState<string | null>(null)

  // Tab 2: Raw YAML Editor
  const [rawYaml, setRawYaml] = useState('')
  const [loadingRaw, setLoadingRaw] = useState(false)
  const [savingRaw, setSavingRaw] = useState(false)
  const [rawError, setRawError] = useState<ConfigValidationDetail | null>(null)
  const [rawReloadNotice, setRawReloadNotice] = useState<string | null>(null)
  const rawNoticeTimerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (rawNoticeTimerRef.current !== null) {
        window.clearTimeout(rawNoticeTimerRef.current)
      }
    }
  }, [])

  const loadStructuredConfig = useCallback(async () => {
    setLoadingConfig(true)
    setVisualError(null)
    try {
      const cfg = await api.getConfig()
      setConfigDraft(cfg)
      setDirtyPriorityLangs(new Set())
      setDirtyAnkiLangs(new Set())
      setCustomVoiceMode(false)
      const availableLangs = Object.keys(cfg.dictionaries || {})
      const preferred =
        (activeLangHint && availableLangs.includes(activeLangHint) && activeLangHint) ||
        (availableLangs.includes(cfg.runtime.default_lang) && cfg.runtime.default_lang) ||
        availableLangs[0] ||
        'en'
      setSelectedLang((prev) => (availableLangs.includes(prev) ? prev : preferred))
    } catch (err) {
      setVisualError(err instanceof Error ? err.message : '加载配置失败')
    } finally {
      setLoadingConfig(false)
    }
  }, [activeLangHint])

  const loadRawConfig = useCallback(
    async (withFeedback = false) => {
      setLoadingRaw(true)
      setRawError(null)
      if (withFeedback) {
        setRawReloadNotice(null)
      }
      try {
        const text = await api.getRawConfig()
        setRawYaml(text)
        if (withFeedback) {
          const timeStr = new Date().toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
          })
          setRawReloadNotice(`已重新读取 (${timeStr})`)
          if (rawNoticeTimerRef.current !== null) {
            window.clearTimeout(rawNoticeTimerRef.current)
          }
          rawNoticeTimerRef.current = window.setTimeout(() => {
            setRawReloadNotice(null)
          }, 3500)
          onNotify?.('已从磁盘重新读取最新 YAML 配置')
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '读取原始 YAML 失败'
        setRawError({ message: msg })
        if (withFeedback) {
          onNotify?.(msg, 'error')
        }
      } finally {
        setLoadingRaw(false)
      }
    },
    [onNotify],
  )

  useEffect(() => {
    if (!open) return
    setRawReloadNotice(null)
    loadStructuredConfig()
    loadRawConfig(false)
  }, [open, loadStructuredConfig, loadRawConfig])

  const languageTabs = useMemo(() => {
    const keys = new Set<string>(['en', 'ja'])
    if (configDraft?.dictionaries) {
      for (const k of Object.keys(configDraft.dictionaries)) {
        keys.add(k)
      }
    }
    return Array.from(keys)
  }, [configDraft])

  const currentLangGroup: LanguageDictionariesConfig = useMemo(() => {
    return (
      configDraft?.dictionaries?.[selectedLang] ?? {
        sources: [],
        field_priority: { ipa: [], word_audio: [], definition: [], examples: [] },
      }
    )
  }, [configDraft, selectedLang])

  const updateLangSources = useCallback(
    (
      lang: string,
      updater: (sources: DictionarySourceConfig[]) => DictionarySourceConfig[],
      syncFieldPriority: boolean,
    ) => {
      setConfigDraft((prev) => {
        if (!prev) return prev
        const existingGroup = prev.dictionaries[lang] ?? {
          sources: [],
          field_priority: { ipa: [], word_audio: [], definition: [], examples: [] },
        }
        const nextSources = updater([...existingGroup.sources])
        const nextIds = nextSources.map((s) => s.id)
        const nextPriority = syncFieldPriority
          ? {
              ipa: [...nextIds],
              word_audio: [...nextIds],
              definition: [...nextIds],
              examples: [...nextIds],
            }
          : existingGroup.field_priority

        return {
          ...prev,
          dictionaries: {
            ...prev.dictionaries,
            [lang]: {
              sources: nextSources,
              field_priority: nextPriority,
            },
          },
        }
      })
      if (syncFieldPriority) {
        setDirtyPriorityLangs((prev) => new Set(prev).add(lang))
      }
    },
    [],
  )

  const orderedModuleSources = useMemo(() => {
    const sources = currentLangGroup.sources
    if (sources.length === 0) return []
    const byId = new Map(sources.map((s) => [s.id, s]))
    const explicit = currentLangGroup.field_priority?.[selectedModule] ?? []
    const out: DictionarySourceConfig[] = []
    const seen = new Set<string>()
    for (const sid of explicit) {
      const s = byId.get(sid)
      if (s && !seen.has(sid)) {
        seen.add(sid)
        out.push(s)
      }
    }
    for (const s of sources) {
      if (!seen.has(s.id)) {
        seen.add(s.id)
        out.push(s)
      }
    }
    return out
  }, [currentLangGroup, selectedModule])

  const handleMoveModulePriority = useCallback(
    (fromIdx: number, toIdx: number) => {
      if (fromIdx === toIdx || toIdx < 0) return
      setConfigDraft((prev) => {
        if (!prev) return prev
        const existingGroup = prev.dictionaries[selectedLang]
        if (!existingGroup) return prev
        const currentIds = orderedModuleSources.map((s) => s.id)
        if (toIdx >= currentIds.length) return prev
        const nextIds = [...currentIds]
        const [moved] = nextIds.splice(fromIdx, 1)
        nextIds.splice(toIdx, 0, moved)
        return {
          ...prev,
          dictionaries: {
            ...prev.dictionaries,
            [selectedLang]: {
              ...existingGroup,
              field_priority: {
                ...existingGroup.field_priority,
                [selectedModule]: nextIds,
              },
            },
          },
        }
      })
      setDirtyPriorityLangs((prev) => new Set(prev).add(selectedLang))
    },
    [orderedModuleSources, selectedLang, selectedModule],
  )

  const handleSetModuleMode = useCallback(
    (dictId: string, mod: ModuleKey, nextMode: ModuleMode) => {
      updateLangSources(
        selectedLang,
        (list) =>
          list.map((item) => {
            if (item.id !== dictId) return item
            const nextModes: Partial<Record<ModuleKey, ModuleMode>> = {
              ...(item.module_modes ?? {}),
              [mod]: nextMode,
            }
            return { ...item, module_modes: nextModes }
          }),
        false,
      )
    },
    [selectedLang, updateLangSources],
  )

  const handleRunHealthCheck = useCallback(async () => {
    setCheckingHealth(true)
    setVisualError(null)
    try {
      const report = await api.runHealthCheck()
      setHealthReport(report)
    } catch (err) {
      setVisualError(err instanceof Error ? err.message : '连通性自检请求失败')
    } finally {
      setCheckingHealth(false)
    }
  }, [])

  const handleSaveVisual = useCallback(async () => {
    if (!configDraft || savingVisual) return
    setSavingVisual(true)
    setVisualError(null)
    try {
      const dictsToSend: Record<string, LanguageDictionariesConfig> = {}
      for (const [lang, group] of Object.entries(configDraft.dictionaries)) {
        dictsToSend[lang] = dirtyPriorityLangs.has(lang)
          ? group
          : { sources: group.sources, field_priority: group.field_priority }
      }
      const ankiMappingsToSend: Record<string, { dedup_mode?: DedupMode }> = {}
      for (const lang of dirtyAnkiLangs) {
        const mode = configDraft.anki?.mappings?.[lang]?.dedup_mode
        if (mode) {
          ankiMappingsToSend[lang] = { dedup_mode: mode }
        }
      }
      const ankiPayload: {
        mappings?: Record<string, { dedup_mode?: DedupMode }>
      } = {}
      if (Object.keys(ankiMappingsToSend).length > 0) {
        ankiPayload.mappings = ankiMappingsToSend
      }
      const updated = await api.updateConfig({
        dictionaries: dictsToSend,
        llm: {
          default_provider: configDraft.llm.default_provider,
          task_routing: configDraft.llm.task_routing,
        },
        tts: {
          enabled: configDraft.tts.enabled,
          default_engine: configDraft.tts.default_engine,
          auto_generate_on_select: configDraft.tts.auto_generate_on_select,
          voices: configDraft.tts.voices,
        },
        ...(Object.keys(ankiPayload).length > 0 ? { anki: ankiPayload } : {}),
      })
      setConfigDraft(updated)
      setDirtyPriorityLangs(new Set())
      setDirtyAnkiLangs(new Set())
      await loadRawConfig(false)
      onConfigReloaded('配置已保存并热重载（单词典缓存已保留）')
    } catch (err) {
      setVisualError(err instanceof Error ? err.message : '保存配置失败')
    } finally {
      setSavingVisual(false)
    }
  }, [
    configDraft,
    dirtyAnkiLangs,
    dirtyPriorityLangs,
    loadRawConfig,
    onConfigReloaded,
    savingVisual,
  ])

  const handleSaveRaw = useCallback(async () => {
    if (savingRaw) return
    setSavingRaw(true)
    setRawError(null)
    try {
      const res = await api.updateRawConfig(rawYaml)
      setConfigDraft(res.config)
      setDirtyPriorityLangs(new Set())
      setDirtyAnkiLangs(new Set())
      setCustomVoiceMode(false)
      onConfigReloaded('YAML 校验通过并已原子落盘热重载')
    } catch (err) {
      const typed = err as Error & { detail?: ConfigValidationDetail | string }
      if (typed.detail && typeof typed.detail === 'object') {
        setRawError(typed.detail)
      } else {
        setRawError({
          message: typed.message || 'YAML 校验失败，磁盘文件未修改',
        })
      }
    } finally {
      setSavingRaw(false)
    }
  }, [onConfigReloaded, rawYaml, savingRaw])

  const handleRawKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Tab') {
      e.preventDefault()
      const el = e.currentTarget
      const start = el.selectionStart
      const end = el.selectionEnd
      const next = rawYaml.slice(0, start) + '  ' + rawYaml.slice(end)
      setRawYaml(next)
      requestAnimationFrame(() => {
        el.selectionStart = el.selectionEnd = start + 2
      })
    }
  }

  if (!open) return null

  const providerNames = Object.keys(configDraft?.llm.providers || {})
  const currentVoice = configDraft?.tts.voices?.[selectedLang] ?? ''
  const voicePresetItems = getVoicePresetItemsForLang(selectedLang)
  const isPresetVoice = voicePresetItems.some((item) => item.value === currentVoice)
  const isCustomVoiceActive =
    customVoiceMode || (Boolean(currentVoice.trim()) && !isPresetVoice)

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-stone-900/30 dark:bg-black/50 backdrop-blur-[1px] transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Right Slide-Over Panel (520px, within 480-560px spec) */}
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="工作台配置抽屉"
        className="relative z-50 w-[520px] max-w-[92vw] h-full bg-white dark:bg-stone-900 border-l border-stone-200 dark:border-stone-800 shadow-2xl flex flex-col"
      >
        {/* Header */}
        <div className="shrink-0 border-b border-stone-200 dark:border-stone-800 px-5 pt-4 pb-3 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
                工作台配置与自检
              </h2>
              <p className="text-[11px] text-stone-400 dark:text-stone-500 font-mono truncate max-w-[360px]">
                {configDraft?.config_path || 'config.local.yaml'}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              title="关闭 (Esc)"
              className="rounded-md p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 transition cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* Dual Tabs */}
          <div className="grid grid-cols-2 rounded-lg bg-stone-100 dark:bg-stone-800 p-1 text-xs font-medium">
            <button
              type="button"
              onClick={() => setActiveTab('visual')}
              className={`inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 transition cursor-pointer ${
                activeTab === 'visual'
                  ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-2xs'
                  : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
              }`}
            >
              <Sliders className="h-3.5 w-3.5" />
              快捷配置与自检
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('raw')}
              className={`inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 transition cursor-pointer ${
                activeTab === 'raw'
                  ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-2xs'
                  : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              高级 YAML
            </button>
          </div>
        </div>

        {/* Tab 1: Visual Quick Config & Health Check */}
        {activeTab === 'visual' ? (
          <>
            <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-5">
              {visualError && (
                <div className="rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/50 px-3 py-2 text-xs text-red-700 dark:text-red-300 flex items-start gap-2">
                  <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                  <span>{visualError}</span>
                </div>
              )}

              {/* 1. One-Click Connectivity Health Check */}
              <section className="rounded-xl border border-stone-200 dark:border-stone-800 bg-stone-50/60 dark:bg-stone-950/50 p-3.5 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Activity className="h-3.5 w-3.5 text-stone-600 dark:text-stone-400" />
                    <h3 className="text-xs font-semibold text-stone-700 dark:text-stone-200">
                      连通性自检
                    </h3>
                    {healthReport && (
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                          healthReport.status === 'ok'
                            ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300'
                            : healthReport.status === 'degraded'
                              ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                              : 'bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300'
                        }`}
                      >
                        {healthReport.status === 'ok'
                          ? '全部正常'
                          : healthReport.status === 'degraded'
                            ? '部分异常'
                            : '连接失败'}{' '}
                        · {healthReport.total_latency_ms}ms
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={checkingHealth}
                    onClick={handleRunHealthCheck}
                    className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 disabled:opacity-50 transition cursor-pointer"
                  >
                    {checkingHealth ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    {checkingHealth ? '探测中...' : '测试所有连接'}
                  </button>
                </div>

                {healthReport ? (
                  <div className="space-y-1.5 text-xs">
                    {[
                      healthReport.anki,
                      healthReport.tts,
                      ...healthReport.llm_providers,
                      ...healthReport.dictionaries,
                    ].map((item, idx) => (
                      <div
                        key={`${item.id ?? item.name}-${idx}`}
                        className="flex items-start justify-between gap-2 rounded-lg bg-white dark:bg-stone-900 border border-stone-200/80 dark:border-stone-800 px-2.5 py-1.5"
                      >
                        <div className="flex items-start gap-2 min-w-0">
                          <span
                            className={`mt-1.5 h-2 w-2 rounded-full shrink-0 ${probeDotClass(
                              item.status,
                            )}`}
                          />
                          <div className="min-w-0">
                            <div className="font-medium text-stone-800 dark:text-stone-100 flex items-center gap-1.5">
                              <span className="truncate">{item.name}</span>
                              {item.lang && (
                                <span className="rounded bg-stone-100 dark:bg-stone-800 px-1 py-0.2 text-[10px] font-mono uppercase text-stone-500 dark:text-stone-400">
                                  {item.lang}
                                </span>
                              )}
                            </div>
                            <p className="text-[11px] text-stone-500 dark:text-stone-400 break-all">
                              {item.detail}
                            </p>
                          </div>
                        </div>
                        <span className="shrink-0 font-mono text-[10px] text-stone-400 tabular-nums mt-0.5">
                          {item.latency_ms}ms
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-[11px] text-stone-400 dark:text-stone-500">
                    点击「测试所有连接」并发探测 AnkiConnect、LLM Provider、TTS 及已启用词典 SQLite（单项限时 3s）。
                  </p>
                )}
              </section>

              {loadingConfig && !configDraft ? (
                <div className="py-10 text-center text-xs text-stone-400">正在加载配置...</div>
              ) : configDraft ? (
                <>
                  {/* 2. Per-Language & Per-Module Independent Dictionary Scheduling & Priority */}
                  <section className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                        分语种 · 分模块独立调度与优先级
                      </h3>
                      <div className="inline-flex items-center gap-1">
                        {languageTabs.map((lang) => (
                          <button
                            key={lang}
                            type="button"
                            onClick={() => {
                              setSelectedLang(lang)
                              setCustomVoiceMode(false)
                            }}
                            className={`rounded-md px-2 py-0.5 text-[11px] font-mono uppercase transition cursor-pointer ${
                              selectedLang === lang
                                ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900'
                                : 'bg-stone-100 text-stone-600 hover:bg-stone-200 dark:bg-stone-800 dark:text-stone-300 dark:hover:bg-stone-700'
                            }`}
                          >
                            {lang}
                          </button>
                        ))}
                      </div>
                    </div>

                    {/* Per-Module Selector Tabs */}
                    <div className="grid grid-cols-4 rounded-lg bg-stone-100 dark:bg-stone-800 p-0.5 text-[11px] font-medium">
                      {MODULE_TABS.map((m) => (
                        <button
                          key={m.key}
                          type="button"
                          onClick={() => {
                            setSelectedModule(m.key)
                            setDragIndex(null)
                          }}
                          className={`rounded-md py-1 transition cursor-pointer ${
                            selectedModule === m.key
                              ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-2xs'
                              : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
                          }`}
                        >
                          {m.label}
                        </button>
                      ))}
                    </div>

                    {orderedModuleSources.length === 0 ? (
                      <div className="rounded-xl border border-dashed border-stone-300 dark:border-stone-700 bg-stone-50/50 dark:bg-stone-950/40 px-4 py-6 text-center text-xs text-stone-500 dark:text-stone-400">
                        语种 <span className="font-mono uppercase">{selectedLang}</span> 暂未挂载词典源，可切换至「高级 YAML」配置索引路径与选择器。
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {orderedModuleSources.map((src, idx) => {
                          const curMode = effectiveModuleMode(src, selectedModule)
                          const isOffForModule = curMode === 'off'
                          return (
                            <div
                              key={`${selectedModule}-${src.id}`}
                              draggable
                              onDragStart={() => setDragIndex(idx)}
                              onDragOver={(e) => e.preventDefault()}
                              onDrop={() => {
                                if (dragIndex !== null && dragIndex !== idx) {
                                  handleMoveModulePriority(dragIndex, idx)
                                }
                                setDragIndex(null)
                              }}
                              onDragEnd={() => setDragIndex(null)}
                              className={`rounded-xl border px-3 py-2.5 transition ${
                                dragIndex === idx
                                  ? 'border-stone-400 bg-stone-100/70 dark:bg-stone-800 opacity-75'
                                  : src.enabled && !isOffForModule
                                    ? 'border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900'
                                    : 'border-stone-200/70 dark:border-stone-800/60 bg-stone-50/70 dark:bg-stone-950/40 opacity-65'
                              }`}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="flex items-center gap-2 min-w-0">
                                  <GripVertical
                                    className="h-3.5 w-3.5 text-stone-300 dark:text-stone-600 cursor-grab shrink-0"
                                    aria-hidden="true"
                                  />
                                  <div className="min-w-0">
                                    <div className="flex items-center gap-1.5">
                                      <span className="text-xs font-semibold text-stone-800 dark:text-stone-100 truncate">
                                        {src.label || src.id}
                                      </span>
                                      <span
                                        className={`rounded border px-1.5 py-0.2 text-[10px] font-mono font-medium ${tierBadgeClass(
                                          src.tier,
                                        )}`}
                                      >
                                        {tierShortLabel(src.tier)}
                                      </span>
                                    </div>
                                    <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[10px] text-stone-400 dark:text-stone-500">
                                      {MODULE_TABS.map((mt) => {
                                        const mm = effectiveModuleMode(src, mt.key)
                                        const isCur = mt.key === selectedModule
                                        return (
                                          <span
                                            key={mt.key}
                                            className={`rounded px-1 py-0.2 ${
                                              isCur
                                                ? 'bg-stone-200/90 dark:bg-stone-700 text-stone-800 dark:text-stone-100 font-medium'
                                                : mm === 'off'
                                                  ? 'line-through opacity-60'
                                                  : ''
                                            }`}
                                          >
                                            {mt.short}:{moduleModeLabel(mm)}
                                          </span>
                                        )
                                      })}
                                    </div>
                                  </div>
                                </div>

                                <div className="flex items-center gap-1.5 shrink-0">
                                  <select
                                    aria-label={`${src.label} ${selectedModule} 模块模式`}
                                    value={curMode}
                                    onChange={(e) =>
                                      handleSetModuleMode(
                                        src.id,
                                        selectedModule,
                                        e.target.value as ModuleMode,
                                      )
                                    }
                                    className="rounded-md border border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 px-1.5 py-1 text-[11px] text-stone-700 dark:text-stone-200 focus:border-stone-400 focus:outline-none"
                                  >
                                    <option value="always">always (自动)</option>
                                    <option value="on_demand">on_demand (按需)</option>
                                    <option value="fallback">fallback (兜底)</option>
                                    <option value="off">off (关闭)</option>
                                  </select>

                                  <div className="inline-flex flex-col">
                                    <button
                                      type="button"
                                      disabled={idx === 0}
                                      onClick={() => handleMoveModulePriority(idx, idx - 1)}
                                      title="上移当前模块优先级"
                                      className="rounded p-0.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 disabled:opacity-25 cursor-pointer"
                                    >
                                      <ArrowUp className="h-3 w-3" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={idx === orderedModuleSources.length - 1}
                                      onClick={() => handleMoveModulePriority(idx, idx + 1)}
                                      title="下移当前模块优先级"
                                      className="rounded p-0.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 disabled:opacity-25 cursor-pointer"
                                    >
                                      <ArrowDown className="h-3 w-3" />
                                    </button>
                                  </div>

                                  <button
                                    type="button"
                                    role="switch"
                                    aria-checked={src.enabled}
                                    aria-label={`全局启用 ${src.label}`}
                                    title="全局启用/停用该词典"
                                    onClick={() =>
                                      updateLangSources(
                                        selectedLang,
                                        (list) =>
                                          list.map((item) =>
                                            item.id === src.id
                                              ? { ...item, enabled: !item.enabled }
                                              : item,
                                          ),
                                        false,
                                      )
                                    }
                                    className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors cursor-pointer ${
                                      src.enabled
                                        ? 'bg-stone-900 dark:bg-stone-100'
                                        : 'bg-stone-300 dark:bg-stone-700'
                                    }`}
                                  >
                                    <span
                                      className={`inline-block h-4 w-4 transform rounded-full bg-white dark:bg-stone-900 shadow transition mt-0.5 ${
                                        src.enabled ? 'translate-x-4.5' : 'translate-x-0.5'
                                      }`}
                                    />
                                  </button>
                                </div>
                              </div>
                            </div>
                          )
                        })}
                        <p className="text-[11px] text-stone-400 dark:text-stone-500">
                          拖拽或点击上下箭仅调整当前模块的独立优先级，互不覆盖其他模块；可为每本词典单独设置自动/按需/关闭。
                        </p>
                      </div>
                    )}
                  </section>

                  {/* 3. LLM & TTS Quick Switch */}
                  <section className="space-y-3 border-t border-stone-100 dark:border-stone-800 pt-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                      模型路由与 TTS 快捷切换
                    </h3>

                    <div className="grid grid-cols-1 gap-2.5 text-xs">
                      <label className="flex items-center justify-between gap-3">
                        <span className="text-stone-600 dark:text-stone-300">默认 LLM Provider</span>
                        <select
                          value={configDraft.llm.default_provider}
                          onChange={(e) =>
                            setConfigDraft((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    llm: { ...prev.llm, default_provider: e.target.value },
                                  }
                                : prev,
                            )
                          }
                          className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                        >
                          {providerNames.map((pName) => (
                            <option key={pName} value={pName}>
                              {pName} ({configDraft.llm.providers[pName]?.model})
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="flex items-center justify-between gap-3">
                        <span className="text-stone-600 dark:text-stone-300">L3 词典提取模型</span>
                        <select
                          value={
                            configDraft.llm.task_routing.l3_mdx_extraction ??
                            configDraft.llm.default_provider
                          }
                          onChange={(e) =>
                            setConfigDraft((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    llm: {
                                      ...prev.llm,
                                      task_routing: {
                                        ...prev.llm.task_routing,
                                        l3_mdx_extraction: e.target.value,
                                      },
                                    },
                                  }
                                : prev,
                            )
                          }
                          className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                        >
                          {providerNames.map((pName) => (
                            <option key={pName} value={pName}>
                              {pName} ({configDraft.llm.providers[pName]?.model})
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="flex items-center justify-between gap-3">
                        <span className="text-stone-600 dark:text-stone-300">AI 造句模型 (G)</span>
                        <select
                          value={
                            configDraft.llm.task_routing.example_generation ??
                            configDraft.llm.default_provider
                          }
                          onChange={(e) =>
                            setConfigDraft((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    llm: {
                                      ...prev.llm,
                                      task_routing: {
                                        ...prev.llm.task_routing,
                                        example_generation: e.target.value,
                                      },
                                    },
                                  }
                                : prev,
                            )
                          }
                          className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                        >
                          {providerNames.map((pName) => (
                            <option key={pName} value={pName}>
                              {pName} ({configDraft.llm.providers[pName]?.model})
                            </option>
                          ))}
                        </select>
                      </label>

                      <div className="flex items-center justify-between gap-3 pt-1">
                        <span className="text-stone-600 dark:text-stone-300">启用 TTS 音频兜底</span>
                        <button
                          type="button"
                          role="switch"
                          aria-checked={configDraft.tts.enabled}
                          onClick={() =>
                            setConfigDraft((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    tts: { ...prev.tts, enabled: !prev.tts.enabled },
                                  }
                                : prev,
                            )
                          }
                          className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors cursor-pointer ${
                            configDraft.tts.enabled
                              ? 'bg-stone-900 dark:bg-stone-100'
                              : 'bg-stone-300 dark:bg-stone-700'
                          }`}
                        >
                          <span
                            className={`inline-block h-4 w-4 transform rounded-full bg-white dark:bg-stone-900 shadow transition mt-0.5 ${
                              configDraft.tts.enabled ? 'translate-x-4.5' : 'translate-x-0.5'
                            }`}
                          />
                        </button>
                      </div>

                      <div className="space-y-1.5">
                        <label className="flex items-center justify-between gap-3">
                          <span className="text-stone-600 dark:text-stone-300">
                            TTS 音色 (<span className="font-mono uppercase">{selectedLang}</span>)
                          </span>
                          <select
                            aria-label={`TTS 音色 (${selectedLang})`}
                            value={
                              isCustomVoiceActive
                                ? CUSTOM_VOICE_OPTION
                                : isPresetVoice
                                  ? currentVoice
                                  : (voicePresetItems[0]?.value ?? CUSTOM_VOICE_OPTION)
                            }
                            onChange={(e) => {
                              const nextVal = e.target.value
                              if (nextVal === CUSTOM_VOICE_OPTION) {
                                setCustomVoiceMode(true)
                                return
                              }
                              setCustomVoiceMode(false)
                              setConfigDraft((prev) =>
                                prev
                                  ? {
                                      ...prev,
                                      tts: {
                                        ...prev.tts,
                                        voices: {
                                          ...prev.tts.voices,
                                          [selectedLang]: nextVal,
                                        },
                                      },
                                    }
                                  : prev,
                              )
                            }}
                            className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                          >
                            {voicePresetItems.map((voice) => (
                              <option key={voice.value} value={voice.value}>
                                {voice.label}
                              </option>
                            ))}
                            <option value={CUSTOM_VOICE_OPTION}>自定义音色...</option>
                          </select>
                        </label>
                        {isCustomVoiceActive && (
                          <div className="flex justify-end">
                            <input
                              type="text"
                              aria-label={`自定义 TTS 音色 (${selectedLang})`}
                              value={currentVoice}
                              onChange={(e) =>
                                setConfigDraft((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        tts: {
                                          ...prev.tts,
                                          voices: {
                                            ...prev.tts.voices,
                                            [selectedLang]: e.target.value,
                                          },
                                        },
                                      }
                                    : prev,
                                )
                              }
                              placeholder="输入 Edge-TTS 音色 ID，如 en-IE-EmilyNeural"
                              className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs font-mono text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                            />
                          </div>
                        )}
                      </div>

                      <label className="flex items-center justify-between gap-3 pt-1">
                        <span className="text-stone-600 dark:text-stone-300">
                          进料去重策略 (<span className="font-mono uppercase">{selectedLang}</span>)
                        </span>
                        <select
                          aria-label={`进料去重策略 (${selectedLang})`}
                          value={
                            configDraft.anki?.mappings?.[selectedLang]?.dedup_mode ?? 'strict'
                          }
                          onChange={(e) => {
                            const nextMode = e.target.value as DedupMode
                            setConfigDraft((prev) => {
                              if (!prev) return prev
                              const prevMappings = prev.anki?.mappings ?? {}
                              return {
                                ...prev,
                                anki: {
                                  ...prev.anki,
                                  mappings: {
                                    ...prevMappings,
                                    [selectedLang]: {
                                      ...prevMappings[selectedLang],
                                      dedup_mode: nextMode,
                                    },
                                  },
                                },
                              }
                            })
                            setDirtyAnkiLangs((prev) => new Set(prev).add(selectedLang))
                          }}
                          className="w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                        >
                          <option value="strict">strict（严格去重，默认）</option>
                          <option value="warn">warn（允许一词多卡并提示）</option>
                          <option value="off">off（关闭进料去重）</option>
                        </select>
                      </label>
                    </div>
                  </section>

                  {/* 4. Delivery Mode & Quick-Capture API (Desktop / Cloud / Mobile) */}
                  <section className="space-y-3 border-t border-stone-100 dark:border-stone-800 pt-4">
                    <div className="flex items-center gap-1.5">
                      <Smartphone className="h-3.5 w-3.5 text-stone-500 dark:text-stone-400" />
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                        输出模式与随手投递 API
                      </h3>
                    </div>

                    <div className="space-y-2.5 text-xs">
                      {/* Read-only Delivery Mode & Live Channel Status Card (V1.6) */}
                      {(() => {
                        const configuredMode =
                          ankiStatus?.configured_mode ??
                          configDraft.anki?.delivery_mode ??
                          'hybrid'
                        const modeSource: DeliveryModeSource =
                          ankiStatus?.mode_source ??
                          configDraft.anki?.delivery_mode_source ??
                          'default'
                        const sourceMeta = deliveryModeSourceLabel(modeSource)
                        const isOnline = ankiStatus?.anki_online ?? ankiStatus?.online ?? false
                        const isApkgCh = deliveryChannel === 'apkg'

                        return (
                          <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-950/50 p-3 space-y-2.5">
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-stone-600 dark:text-stone-300 font-medium">
                                  配置模式
                                </span>
                                <span className="rounded bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900 px-1.5 py-0.5 font-mono text-[11px] font-semibold">
                                  {configuredMode}
                                </span>
                                <span
                                  className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${sourceMeta.badgeClass}`}
                                >
                                  来源：{sourceMeta.text}
                                </span>
                              </div>
                              <button
                                type="button"
                                disabled={probingDelivery}
                                onClick={() => {
                                  setProbingDelivery(true)
                                  void onRefreshAnkiStatus().finally(() =>
                                    setProbingDelivery(false),
                                  )
                                }}
                                className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 disabled:opacity-50 transition cursor-pointer shrink-0"
                              >
                                {probingDelivery ? (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                  <RefreshCw className="h-3 w-3" />
                                )}
                                立即重新检测
                              </button>
                            </div>

                            <div className="grid grid-cols-2 gap-2 text-[11px]">
                              <div className="rounded-lg bg-white dark:bg-stone-900 border border-stone-200/80 dark:border-stone-800 px-2.5 py-1.5">
                                <div className="text-[10px] text-stone-400 dark:text-stone-500">
                                  当前生效通道
                                </div>
                                <div
                                  className={`mt-0.5 font-medium flex items-center gap-1.5 ${
                                    isApkgCh
                                      ? 'text-sky-700 dark:text-sky-300'
                                      : 'text-emerald-700 dark:text-emerald-300'
                                  }`}
                                >
                                  <span
                                    className={`h-1.5 w-1.5 rounded-full ${
                                      isApkgCh ? 'bg-sky-500' : 'bg-emerald-500'
                                    }`}
                                  />
                                  {isApkgCh ? 'APKG 导出' : 'AnkiConnect 直推'}
                                </div>
                              </div>
                              <div className="rounded-lg bg-white dark:bg-stone-900 border border-stone-200/80 dark:border-stone-800 px-2.5 py-1.5">
                                <div className="text-[10px] text-stone-400 dark:text-stone-500">
                                  AnkiConnect 状态
                                </div>
                                <div className="mt-0.5 font-medium text-stone-700 dark:text-stone-200">
                                  {configuredMode === 'apkg'
                                    ? '已跳过探测'
                                    : ankiStatus === null
                                      ? '检测中...'
                                      : isOnline
                                        ? `在线 (v${ankiStatus.api_version ?? 6})`
                                        : '不可达'}
                                </div>
                              </div>
                            </div>

                            {ankiStatus?.reason && (
                              <p className="text-[11px] text-stone-500 dark:text-stone-400 leading-relaxed">
                                {ankiStatus.reason}
                              </p>
                            )}

                            <p className="text-[11px] text-stone-400 dark:text-stone-500 leading-relaxed border-t border-stone-200/70 dark:border-stone-800 pt-2">
                              如需修改，请编辑 <code className="font-mono">config.local.yaml</code> 的{' '}
                              <code className="font-mono">anki.delivery_mode</code> 或环境变量{' '}
                              <code className="font-mono">ANKILOOM_DELIVERY_MODE</code>（环境变量优先）。
                            </p>
                          </div>
                        )
                      })()}

                      <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-950/50 p-3 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-[11px] text-stone-700 dark:text-stone-200 truncate">
                            POST {window.location.origin}/api/intake/capture
                          </span>
                          <span
                            className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              configDraft.auth?.enabled
                                ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300'
                                : 'bg-stone-200/80 text-stone-600 dark:bg-stone-800 dark:text-stone-300'
                            }`}
                          >
                            {configDraft.auth?.enabled ? '已开启 Bearer 鉴权' : '免密直连'}
                          </span>
                        </div>
                        <p className="text-[11px] text-stone-500 dark:text-stone-400 leading-relaxed">
                          在 iOS 快捷指令或浏览器脚本中向该接口发送词头即可入队并自动后台预热。
                        </p>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              const authLine = configDraft.auth?.enabled
                                ? ` \\\n  -H "Authorization: Bearer <YOUR_TOKEN>"`
                                : ''
                              const snippet = `curl -X POST "${window.location.origin}/api/intake/capture" \\\n  -H "Content-Type: application/json"${authLine} \\\n  -d '{"headword":"ephemeral","context_hint":"from reading"}'`
                              void navigator.clipboard?.writeText(snippet)
                              setCopiedSnippet('curl')
                              onNotify?.('已复制随手投递 curl 命令')
                              window.setTimeout(() => setCopiedSnippet(null), 1800)
                            }}
                            className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-[11px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 transition cursor-pointer"
                          >
                            {copiedSnippet === 'curl' ? (
                              <Check className="h-3 w-3 text-emerald-500" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            复制 curl 示例
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              const jsonTpl = JSON.stringify(
                                {
                                  headword: 'ephemeral',
                                  context_hint: 'optional context',
                                  notes: '',
                                },
                                null,
                                2,
                              )
                              void navigator.clipboard?.writeText(jsonTpl)
                              setCopiedSnippet('json')
                              onNotify?.('已复制快捷指令 JSON 模板')
                              window.setTimeout(() => setCopiedSnippet(null), 1800)
                            }}
                            className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-[11px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 transition cursor-pointer"
                          >
                            {copiedSnippet === 'json' ? (
                              <Check className="h-3 w-3 text-emerald-500" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            复制 JSON 模板
                          </button>
                        </div>
                      </div>
                    </div>
                  </section>
                </>
              ) : null}
            </div>

            {/* Tab 1 Footer */}
            <div className="shrink-0 border-t border-stone-200 dark:border-stone-800 bg-stone-50/80 dark:bg-stone-950/60 px-5 py-3 flex items-center justify-between">
              <span className="text-[11px] text-stone-400 dark:text-stone-500">
                按 Esc 关闭 · 保留 YAML 注释
              </span>
              <button
                type="button"
                disabled={savingVisual || !configDraft}
                onClick={handleSaveVisual}
                className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 dark:bg-stone-100 px-3.5 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:bg-stone-300 dark:disabled:bg-stone-700 transition cursor-pointer"
              >
                {savingVisual ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                {savingVisual ? '保存中...' : '保存并热重载'}
              </button>
            </div>
          </>
        ) : (
          /* Tab 2: Raw YAML Editor */
          <>
            <div className="flex-1 min-h-0 flex flex-col px-5 py-4 gap-3">
              {rawError && (
                <div className="shrink-0 rounded-lg border border-red-300 dark:border-red-900 bg-red-50 dark:bg-red-950/50 px-3.5 py-2.5 text-xs text-red-800 dark:text-red-300 space-y-1.5">
                  <div className="flex items-start gap-2 font-medium">
                    <AlertTriangle className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400 mt-0.5" />
                    <div className="space-y-0.5">
                      <div>
                        {rawError.error_code && (
                          <span className="font-mono mr-1.5">[{rawError.error_code}]</span>
                        )}
                        {rawError.message || 'YAML 校验失败，磁盘文件未修改'}
                      </div>
                      {rawError.line !== null && rawError.line !== undefined && (
                        <div className="text-[11px] font-mono text-red-600 dark:text-red-400">
                          位置：第 {rawError.line} 行
                          {rawError.column ? `，第 ${rawError.column} 列` : ''}
                        </div>
                      )}
                    </div>
                  </div>
                  {rawError.errors && rawError.errors.length > 0 && (
                    <ul className="list-disc pl-6 space-y-0.5 text-[11px] font-mono text-red-700 dark:text-red-300 max-h-28 overflow-y-auto">
                      {rawError.errors.map((e, i) => (
                        <li key={i}>
                          <strong>{e.loc}</strong>: {e.msg}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <div className="flex-1 min-h-0 flex flex-col">
                <textarea
                  value={rawYaml}
                  onChange={(e) => setRawYaml(e.target.value)}
                  onKeyDown={handleRawKeyDown}
                  spellCheck={false}
                  disabled={loadingRaw}
                  placeholder="加载 config.local.yaml 中..."
                  className="flex-1 w-full rounded-xl border border-stone-200 dark:border-stone-800 bg-stone-950 text-stone-100 p-3.5 font-mono text-xs leading-relaxed resize-none focus:border-stone-500 focus:outline-none"
                />
              </div>
            </div>

            {/* Tab 2 Footer */}
            <div className="shrink-0 border-t border-stone-200 dark:border-stone-800 bg-stone-50/80 dark:bg-stone-950/60 px-5 py-3 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <button
                  type="button"
                  disabled={loadingRaw || savingRaw}
                  onClick={() => void loadRawConfig(true)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1.5 text-xs font-medium text-stone-600 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 disabled:opacity-50 transition cursor-pointer shrink-0"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loadingRaw ? 'animate-spin' : ''}`} />
                  {loadingRaw ? '读取中...' : '重新读取'}
                </button>
                {rawReloadNotice && (
                  <span
                    role="status"
                    className="inline-flex items-center gap-1 rounded-full border border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-950/70 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300 truncate"
                  >
                    <Check className="h-3 w-3 shrink-0" />
                    {rawReloadNotice}
                  </span>
                )}
              </div>
              <button
                type="button"
                disabled={savingRaw || loadingRaw}
                onClick={handleSaveRaw}
                className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 dark:bg-stone-100 px-3.5 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:bg-stone-300 dark:disabled:bg-stone-700 transition cursor-pointer shrink-0"
              >
                {savingRaw ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Check className="h-3.5 w-3.5" />
                )}
                {savingRaw ? '校验保存中...' : '校验并保存'}
              </button>
            </div>
          </>
        )}
      </aside>
    </div>
  )
}
