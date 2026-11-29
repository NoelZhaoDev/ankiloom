import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  CopyPlus,
  FastForward,
  Layers,
  Loader2,
  Package,
  Pencil,
  Plus,
  RotateCcw,
  Send,
  Shuffle,
  Sparkles,
  Volume2,
  X,
} from 'lucide-react'
import type {
  CardProposal,
  DeliveryChannel,
  ExampleCandidate,
  PronunciationCandidate,
} from '../api/client'
import type { ExampleSortMode } from '../utils/exampleSort'
import type { NormalizedDefinitionItem } from '../utils/definitionFormat'
import { getSourceColorStyle } from '../utils/sourceColors'
import {
  buildClientTtsUri,
  formatVoiceOptionLabel,
  getVoiceOptionsForLang,
} from '../utils/ttsPreview'
import { DefinitionBuilder } from './DefinitionBuilder'
import { ExtraFieldsEditor, type ResolvedExtraFieldItem } from './ExtraFieldsEditor'

export type OnDemandModule = 'pronunciations' | 'definitions' | 'examples'

export interface OnDemandDictModuleState {
  pronunciations: boolean
  definitions: boolean
  examples: boolean
}

interface ReviewStageProps {
  proposal: CardProposal | null
  deliveryChannel: DeliveryChannel
  loading: boolean
  batchTotal: number
  approvedCount: number
  ipaDraft: string
  posDraft: string
  definitionDraft: string
  definitionError: boolean
  templateMapsPos: boolean
  includePosPrefix: boolean
  extraFieldConfigs: ResolvedExtraFieldItem[]
  extraDrafts: Record<string, string>
  examplePage: number
  exampleSortMode: ExampleSortMode
  displayedPronunciations: PronunciationCandidate[]
  displayedExamples: ExampleCandidate[]
  exampleCountBySenseKey: Record<string, number>
  hasSelectedSenses: boolean
  matchedExampleIds: Set<string>
  matchedExampleCount: number
  onlySenseMatchedExamples: boolean
  senseFilterFallbackToAll: boolean
  orderedSourceIds: string[]
  hasEnabledDictForLang?: boolean
  onDemandModuleState: Record<string, OnDemandDictModuleState>
  playingTarget: string | null
  generatingExamples: boolean
  cloningProposal: boolean
  enrichingDictId: string | null
  selectingExampleId: string | null
  siblingCardInfo: { index: number; total: number }
  rightPaneOpen: boolean
  ttsEnabled?: boolean
  ttsEngine: string
  ttsDefaultVoice: string
  synthesizingWordTts?: boolean
  onIpaChange: (val: string) => void
  onIpaBlur: () => void
  onSelectIpaOnly: (ipa: string) => void
  onPosChange: (val: string) => void
  onPosBlur: () => void
  onAutoSyncPos: (val: string) => void
  onIncludePosPrefixChange: (next: boolean) => void
  onDefinitionChange: (val: string) => void
  onDefinitionBlur: () => void
  onApplyStructuredDefinition: (val: string) => void
  onExtraFieldChange: (key: string, val: string) => void
  onExtraFieldBlur: (key: string) => void
  onRestoreReloomExtraField: (key: string) => void
  onSelectedDefinitionItemsChange: (items: NormalizedDefinitionItem[]) => void
  onToggleOnlySenseMatchedExamples: () => void
  onSelectPronunciation: (p: PronunciationCandidate) => void
  onPlayWordAudio: () => void
  onSynthesizeWordTts?: () => void
  onClearWordTts?: () => void
  onRestoreReloomPronunciation: () => void
  onRestoreReloomExample: () => void
  onSelectExample: (ex: ExampleCandidate) => void
  onReplayPrimary: () => void
  onExamplePageChange: (page: number) => void
  onExampleSortModeChange: (mode: ExampleSortMode) => void
  onGenerateExamples: () => void
  onCloneProposal: () => void
  onEnrichOnDemand: (dictId: string, scope?: OnDemandModule | 'all') => void
  onPreviewCustomTts: (text: string, voice: string) => void
  onApplyCustomExample: (payload: {
    candidateId?: string
    text: string
    translation: string
    voice: string
    audioUri: string
  }) => Promise<void>
  onToggleRightPane: () => void
  onEnsureRawHtmlOpen: () => void
  onApprove: () => void
  onSkip: () => void
  onOpenIntake: () => void
  onPushAnki: () => void
  onExportApkg: () => void
  onResolveConflict: (action: 'recreate' | 'skip' | 'update_whitelist') => void
}

const PAGE_SIZE = 5

const MODULE_LABELS: { key: OnDemandModule; short: string; full: string }[] = [
  { key: 'pronunciations', short: '音', full: '发音/音标' },
  { key: 'definitions', short: '释', full: '释义' },
  { key: 'examples', short: '例', full: '例句' },
]

export function ReviewStage({
  proposal,
  deliveryChannel,
  loading,
  batchTotal,
  approvedCount,
  ipaDraft,
  posDraft,
  definitionDraft,
  definitionError,
  templateMapsPos,
  includePosPrefix,
  extraFieldConfigs,
  extraDrafts,
  examplePage,
  exampleSortMode,
  displayedPronunciations,
  displayedExamples,
  exampleCountBySenseKey,
  hasSelectedSenses,
  matchedExampleIds,
  matchedExampleCount,
  onlySenseMatchedExamples,
  senseFilterFallbackToAll,
  orderedSourceIds,
  hasEnabledDictForLang = true,
  onDemandModuleState,
  playingTarget,
  generatingExamples,
  cloningProposal,
  enrichingDictId,
  selectingExampleId,
  siblingCardInfo,
  rightPaneOpen,
  ttsEnabled = true,
  ttsEngine,
  ttsDefaultVoice,
  synthesizingWordTts = false,
  onIpaChange,
  onIpaBlur,
  onSelectIpaOnly,
  onPosChange,
  onPosBlur,
  onAutoSyncPos,
  onIncludePosPrefixChange,
  onDefinitionChange,
  onDefinitionBlur,
  onApplyStructuredDefinition,
  onExtraFieldChange,
  onExtraFieldBlur,
  onRestoreReloomExtraField,
  onSelectedDefinitionItemsChange,
  onToggleOnlySenseMatchedExamples,
  onSelectPronunciation,
  onPlayWordAudio,
  onSynthesizeWordTts,
  onClearWordTts,
  onRestoreReloomPronunciation,
  onRestoreReloomExample,
  onSelectExample,
  onReplayPrimary,
  onExamplePageChange,
  onExampleSortModeChange,
  onGenerateExamples,
  onCloneProposal,
  onEnrichOnDemand,
  onPreviewCustomTts,
  onApplyCustomExample,
  onToggleRightPane,
  onEnsureRawHtmlOpen,
  onApprove,
  onSkip,
  onOpenIntake,
  onPushAnki,
  onExportApkg,
  onResolveConflict,
}: ReviewStageProps) {
  const [editingExampleKey, setEditingExampleKey] = useState<string | null>(null)
  const [editSentence, setEditSentence] = useState('')
  const [editTranslation, setEditTranslation] = useState('')
  const [editVoice, setEditVoice] = useState('')
  const [applyingCustom, setApplyingCustom] = useState(false)

  useEffect(() => {
    setEditingExampleKey(null)
    setEditSentence('')
    setEditTranslation('')
  }, [proposal?.proposal_id])

  if (loading && !proposal) {
    return (
      <main className="flex-1 min-w-0 min-h-0 flex items-center justify-center p-8">
        <div className="text-sm text-stone-400 dark:text-stone-500">正在加载待审词条...</div>
      </main>
    )
  }

  if (!proposal) {
    return (
      <main className="flex-1 min-w-0 min-h-0 overflow-y-auto flex items-center justify-center p-6 sm:p-8">
        <div className="max-w-md text-center space-y-4">
          <div className="mx-auto h-12 w-12 rounded-2xl bg-emerald-100 dark:bg-emerald-950/70 flex items-center justify-center text-emerald-600 dark:text-emerald-400">
            <Check className="h-6 w-6" />
          </div>
          <div className="space-y-1.5">
            <h1 className="text-lg font-semibold text-stone-800 dark:text-stone-100">
              {batchTotal > 0 ? '本批待审词条已全部处理完毕' : '待审队列已清空'}
            </h1>
            <p className="text-xs text-stone-500 dark:text-stone-400 leading-relaxed">
              {batchTotal > 0
                ? deliveryChannel === 'apkg'
                  ? '可随时打开左侧队列秒回微调，确认无误后打包导出 .apkg 导入手机或桌面 Anki。'
                  : '可随时点击左侧队列轨道中的任意词条或按 ↑/↓ 方向键秒回微调，确认无误后推送至 Anki。'
                : deliveryChannel === 'apkg'
                  ? '点击右上角「导入」投入生词，或通过快捷指令 / API 随手发送词头入队。'
                  : '点击右上角「导入」投入一批新词，或在「更多」菜单中拉取 Anki 返工旗标旧卡。'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {approvedCount > 0 && (
              <button
                type="button"
                onClick={deliveryChannel === 'apkg' ? onExportApkg : onPushAnki}
                className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 dark:bg-stone-100 px-4 py-2 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white transition cursor-pointer"
              >
                {deliveryChannel === 'apkg' ? (
                  <Package className="h-3.5 w-3.5" />
                ) : (
                  <Send className="h-3.5 w-3.5" />
                )}
                {deliveryChannel === 'apkg'
                  ? `导出 ${approvedCount} 张为 APKG`
                  : `推送 ${approvedCount} 张至 Anki`}
              </button>
            )}
            <button
              type="button"
              onClick={onOpenIntake}
              className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-4 py-2 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 transition cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" />
              导入新词开始审核
            </button>
          </div>
        </div>
      </main>
    )
  }

  const totalPages = Math.max(1, Math.ceil(displayedExamples.length / PAGE_SIZE))
  const safePage = Math.min(examplePage, totalPages - 1)
  const visibleExamples = displayedExamples.slice(
    safePage * PAGE_SIZE,
    safePage * PAGE_SIZE + PAGE_SIZE,
  )

  const rawRowEntries = Object.entries(proposal.raw_row).filter(
    ([, v]) => v !== null && v !== undefined && String(v).trim() !== '',
  )

  const onDemandDicts = proposal.available_on_demand_dicts ?? []
  const onDemandAvailMap = proposal.parser_trace.on_demand_available_fields ?? {}
  const getAvailModulesForDict = (dictId: string): OnDemandModule[] => {
    const raw = onDemandAvailMap[dictId]
    if (Array.isArray(raw) && raw.length > 0) {
      return raw as OnDemandModule[]
    }
    return ['pronunciations', 'definitions', 'examples']
  }
  const voiceOptions = getVoiceOptionsForLang(proposal.lang, ttsDefaultVoice)

  const hasPosCandidates = (proposal.candidates.definition_items ?? []).some((d) =>
    Boolean(d.pos?.trim()),
  )
  const showPosInput = templateMapsPos || Boolean(posDraft.trim()) || hasPosCandidates

  const rawReloomOriginal =
    proposal.mode === 'reloom' &&
    proposal.selected_fields.extra &&
    typeof proposal.selected_fields.extra === 'object'
      ? (proposal.selected_fields.extra.reloom_original as
          | {
              ipa?: string
              word_audio_uri?: string | null
              definition?: string
              example_text?: string
              example_translation?: string
              example_audio_uri?: string | null
            }
          | undefined)
      : undefined
  const reloomOriginal =
    rawReloomOriginal && typeof rawReloomOriginal === 'object' ? rawReloomOriginal : null

  const origPronIpa = reloomOriginal?.ipa?.trim() || ''
  const origWordAudioUri = reloomOriginal?.word_audio_uri ?? null
  const hasOriginalPron = Boolean(reloomOriginal && (origWordAudioUri || origPronIpa))
  const isOriginalPronSelected =
    hasOriginalPron &&
    (origWordAudioUri
      ? proposal.selected_fields.word_audio_uri === origWordAudioUri
      : proposal.selected_fields.ipa.trim() === origPronIpa &&
        !proposal.selected_fields.word_audio_uri)

  const origExText = reloomOriginal?.example_text?.trim() || ''
  const origExTrans = reloomOriginal?.example_translation?.trim() || ''
  const origExAudio = reloomOriginal?.example_audio_uri ?? null
  const hasOriginalExample = Boolean(reloomOriginal && (origExText || origExAudio))
  const isUsingOriginalExample =
    hasOriginalExample &&
    proposal.selected_fields.example_text.trim() === origExText &&
    proposal.selected_fields.example_translation.trim() === origExTrans &&
    (proposal.selected_fields.example_audio_uri ?? null) === origExAudio

  const selectedMatchesAnyCandidate = displayedExamples.some(
    (e) => e.text === proposal.selected_fields.example_text,
  )
  const hasCustomAppliedExample =
    !isUsingOriginalExample &&
    Boolean(proposal.selected_fields.example_text.trim()) &&
    !selectedMatchesAnyCandidate

  const openEditorFor = (key: string, initialText: string, initialTranslation: string) => {
    if (editingExampleKey === key) {
      setEditingExampleKey(null)
      return
    }
    setEditingExampleKey(key)
    setEditSentence(initialText)
    setEditTranslation(initialTranslation)
    setEditVoice(voiceOptions[0] || ttsDefaultVoice || 'en-GB-SoniaNeural')
  }

  const handleApplyEdit = async () => {
    const trimmed = editSentence.trim()
    if (!trimmed || applyingCustom) return
    setApplyingCustom(true)
    try {
      const voice = editVoice || voiceOptions[0] || ttsDefaultVoice || 'en-GB-SoniaNeural'
      const audioUri = buildClientTtsUri(ttsEngine, voice, trimmed)
      await onApplyCustomExample({
        candidateId:
          editingExampleKey && editingExampleKey !== '__custom__' ? editingExampleKey : undefined,
        text: trimmed,
        translation: editTranslation.trim(),
        voice,
        audioUri,
      })
      setEditingExampleKey(null)
    } finally {
      setApplyingCustom(false)
    }
  }

  return (
    <main className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
      <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden px-3 sm:px-5 py-3.5 sm:py-4">
        <div className="mx-auto max-w-4xl w-full min-w-0 space-y-3.5 sm:space-y-4">
        {/* Revisiting APPROVED / SKIPPED status indicator */}
        {(proposal.status === 'APPROVED' || proposal.status === 'SKIPPED') && (
          <div
            className={`rounded-lg border px-3.5 py-2 text-xs flex flex-wrap items-center justify-between gap-2 ${
              proposal.status === 'APPROVED'
                ? 'border-emerald-200 dark:border-emerald-900 bg-emerald-50/80 dark:bg-emerald-950/50 text-emerald-800 dark:text-emerald-200'
                : 'border-stone-300 dark:border-stone-700 bg-stone-100/80 dark:bg-stone-800/70 text-stone-700 dark:text-stone-200'
            }`}
          >
            <span className="font-medium">
              {proposal.status === 'APPROVED'
                ? '正在回看已通过词条（可微调后按 Enter 保存更新，或按 S 改为跳过）'
                : '正在回看已跳过词条（按 Enter 可重新确认放行）'}
            </span>
            <span className="text-[11px] font-mono opacity-80">
              {proposal.status}
            </span>
          </div>
        )}

        {/* Error / Conflict Banner (E-ANKI-404 / E-ANKI-DUP) */}
        {(proposal.error_code === 'E-ANKI-404' || proposal.error_code === 'E-ANKI-DUP') && (
          <div className="rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/50 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs text-red-800 dark:text-red-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400" />
              <span>
                <strong className="font-mono mr-1.5">{proposal.error_code}</strong>
                {proposal.error_message || 'Anki 同步存在冲突，请选择处理方式'}
              </span>
            </div>
            <div className="flex items-center gap-2">
              {proposal.error_code === 'E-ANKI-404' ? (
                <button
                  type="button"
                  onClick={() => onResolveConflict('recreate')}
                  className="rounded bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700 cursor-pointer"
                >
                  转为新卡重建
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => onResolveConflict('update_whitelist')}
                  className="rounded bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700 cursor-pointer"
                >
                  仅更新白名单字段
                </button>
              )}
              <button
                type="button"
                onClick={() => onResolveConflict('skip')}
                className="rounded border border-red-200 dark:border-red-800 bg-white dark:bg-stone-900 px-2.5 py-1 text-xs font-medium text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-950 cursor-pointer"
              >
                跳过
              </button>
            </div>
          </div>
        )}

        {/* Parser Warnings */}
        {proposal.parser_trace.warnings.length > 0 && (
          <div className="rounded-lg border border-amber-200 dark:border-amber-900 bg-amber-50/80 dark:bg-amber-950/40 px-3.5 py-2 text-xs text-amber-800 dark:text-amber-200 flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
            <span className="truncate">{proposal.parser_trace.warnings[0]}</span>
          </div>
        )}

        {/* Zero-Dictionary Onboarding Hint */}
        {!hasEnabledDictForLang &&
          (proposal.parser_trace.sources_used?.length ?? 0) === 0 &&
          displayedPronunciations.length === 0 &&
          proposal.candidates.definitions.length === 0 &&
          displayedExamples.length === 0 && (
            <div className="rounded-lg border border-sky-200/80 dark:border-sky-900 bg-sky-50/70 dark:bg-sky-950/40 px-3.5 py-2.5 text-xs text-sky-900 dark:text-sky-200 flex items-start gap-2 leading-relaxed">
              <BookOpen className="h-3.5 w-3.5 shrink-0 mt-0.5 text-sky-600 dark:text-sky-400" />
              <span>
                当前语种（<code className="font-mono font-semibold">{proposal.lang}</code>）尚未挂载本地词典：
                可直接手填释义、按 <kbd className="rounded border border-sky-300 dark:border-sky-700 bg-white/80 dark:bg-sky-900/60 px-1 font-mono text-[11px]">G</kbd> 让 AI 造句并配合 TTS 制卡；
                若想先体验完整词典聚合流程，请在终端运行{' '}
                <code className="rounded bg-white/80 dark:bg-sky-900/70 px-1.5 py-0.5 font-mono text-[11px]">
                  uv run ankiloom setup --demo
                </code>{' '}
                加载内置无版权示例词典。
              </span>
            </div>
          )}

        {/* Headword + Pronunciation + Word Audio */}
        <section className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 sm:p-5 shadow-2xs space-y-3.5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5 min-w-0">
              <div className="flex flex-wrap items-baseline gap-2">
                <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-stone-900 dark:text-stone-50 break-words">
                  {proposal.selected_fields.headword}
                </h1>
                <span className="rounded bg-stone-100 dark:bg-stone-800 px-1.5 py-0.5 text-[11px] font-mono uppercase text-stone-500 dark:text-stone-400">
                  {proposal.lang}
                </span>
                {proposal.context_hint && (
                  <span className="rounded-full bg-amber-50 dark:bg-amber-950/60 border border-amber-200/80 dark:border-amber-800/80 px-2.5 py-0.5 text-xs text-amber-800 dark:text-amber-200">
                    语境：{proposal.context_hint}
                  </span>
                )}
              </div>

              {rawRowEntries.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {rawRowEntries.map(([k, v]) => (
                    <span
                      key={k}
                      className="rounded bg-stone-50 dark:bg-stone-800/80 border border-stone-200/80 dark:border-stone-700 px-2 py-0.5 text-[11px] text-stone-500 dark:text-stone-300"
                    >
                      <span className="font-mono text-stone-400 dark:text-stone-500">{k}:</span>{' '}
                      {String(v)}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                disabled={cloningProposal}
                onClick={onCloneProposal}
                title="同词头拆新卡：复用已缓存词典候选池，插入队列制作第二张卡片"
                aria-label="同词头拆新卡"
                className="inline-flex items-center justify-center rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 p-1.5 text-stone-500 dark:text-stone-400 hover:bg-stone-50 dark:hover:bg-stone-800 hover:text-stone-900 dark:hover:text-stone-100 disabled:opacity-50 transition cursor-pointer"
              >
                {cloningProposal ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <CopyPlus className="h-3.5 w-3.5" />
                )}
              </button>

              <button
                type="button"
                onClick={onPlayWordAudio}
                title="重播单词发音 (W)"
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                  playingTarget === 'word'
                    ? 'border-emerald-300 dark:border-emerald-700 bg-emerald-50 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-200'
                    : 'border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700'
                }`}
              >
                <Volume2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">发音</span>
                <span className="kbd-cap">W</span>
              </button>

              <button
                type="button"
                onClick={onToggleRightPane}
                title="展开或收起右侧参考与预览栏 (R)"
                className={`hidden lg:inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                  rightPaneOpen
                    ? 'border-stone-400 dark:border-stone-600 bg-stone-100 dark:bg-stone-800 text-stone-900 dark:text-stone-100'
                    : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-600 dark:text-stone-300 hover:bg-stone-50 dark:hover:bg-stone-800'
                }`}
              >
                <BookOpen className="h-3.5 w-3.5" />
                <span>原词典</span>
                <span className="kbd-cap">R</span>
              </button>
            </div>
          </div>

          {/* Multi-card / Existing Anki Headword Notice */}
          {((proposal.existing_anki_count ?? 0) > 0 || siblingCardInfo.total > 1) && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-indigo-200/80 dark:border-indigo-900/70 bg-indigo-50/60 dark:bg-indigo-950/35 px-3 py-1.5 text-[11px] text-indigo-800 dark:text-indigo-200">
              <Layers className="h-3.5 w-3.5 shrink-0 text-indigo-500 dark:text-indigo-400" />
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
                {(proposal.existing_anki_count ?? 0) > 0 && (
                  <span>
                    Anki 中已有 <strong>{proposal.existing_anki_count}</strong> 张「
                    {proposal.selected_fields.headword}」卡片
                  </span>
                )}
                {siblingCardInfo.total > 1 && (
                  <span>
                    本批队列共 <strong>{siblingCardInfo.total}</strong> 张同词头卡片（第{' '}
                    {siblingCardInfo.index}/{siblingCardInfo.total} 张）
                  </span>
                )}
              </div>
            </div>
          )}

          {/* Pronunciations Header + Inline IPA Tweaker + Grouped Color-Coded IPA / Accent Switcher */}
          <div className="space-y-2 pt-0.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-[11px] font-medium text-stone-400 dark:text-stone-500 shrink-0">
                  音标 / 发音
                </span>
                <input
                  type="text"
                  aria-label="当前音标 IPA"
                  value={ipaDraft}
                  onChange={(e) => onIpaChange(e.target.value)}
                  onBlur={onIpaBlur}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
                      e.currentTarget.blur()
                    }
                  }}
                  placeholder="手改音标 / IPA..."
                  className="w-44 sm:w-56 rounded-md border border-stone-200 dark:border-stone-700 bg-stone-50/70 dark:bg-stone-950/60 px-2 py-0.5 font-mono text-xs text-stone-800 dark:text-stone-100 placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:border-stone-400 dark:focus:border-stone-500 focus:bg-white dark:focus:bg-stone-950 focus:outline-none transition"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {hasOriginalPron && (
                <button
                  type="button"
                  onClick={onRestoreReloomPronunciation}
                  title={
                    origWordAudioUri
                      ? '保持或恢复原 Anki 卡片的音标与单词发音并试听'
                      : '恢复原 Anki 卡片的音标（原卡无单词音频）'
                  }
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition cursor-pointer ${
                    isOriginalPronSelected
                      ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-950 shadow-xs'
                      : 'border-amber-300 dark:border-amber-700/80 bg-amber-50/80 dark:bg-amber-950/40 text-amber-900 dark:text-amber-200 hover:bg-amber-100/80 dark:hover:bg-amber-950/70'
                  }`}
                >
                  <span className="h-1.5 w-1.5 rounded-full shrink-0 bg-amber-500" />
                  <span className="font-mono">{origPronIpa || '原卡发音'}</span>
                  {origWordAudioUri && <Volume2 className="h-3 w-3 opacity-75" />}
                  <span
                    className={`rounded border px-1.5 py-0.2 text-[10px] font-medium ${
                      isOriginalPronSelected
                        ? 'border-amber-400/50 bg-amber-400/20 text-amber-200 dark:border-amber-700/40 dark:bg-amber-200 dark:text-amber-900'
                        : 'border-amber-300 dark:border-amber-700 bg-white/80 dark:bg-amber-950/80 text-amber-800 dark:text-amber-200'
                    }`}
                  >
                    {isOriginalPronSelected ? '原卡 · 保持原样' : '原卡'}
                  </span>
                </button>
              )}

              {displayedPronunciations.length > 0 ? (
                (() => {
                  // Group identical (source_dict, ipa value) entries sharing UK/US audios into one clean pill
                  const groups: {
                    key: string
                    sourceId: string
                    sourceBadge: string
                    value: string
                    items: PronunciationCandidate[]
                  }[] = []
                  const groupIndexByKey = new Map<string, number>()

                  for (const pron of displayedPronunciations) {
                    const sourceId = pron.source_dict || pron.source
                    const sourceBadge = pron.source_label || sourceId
                    const val = pron.value.trim()
                    const groupKey = val ? `${sourceId}::${val}` : `${sourceId}::__audio_${groups.length}`
                    const existingIdx = groupIndexByKey.get(groupKey)
                    if (existingIdx !== undefined) {
                      groups[existingIdx].items.push(pron)
                    } else if (groups.length < 12) {
                      groupIndexByKey.set(groupKey, groups.length)
                      groups.push({
                        key: groupKey,
                        sourceId,
                        sourceBadge,
                        value: val,
                        items: [pron],
                      })
                    }
                  }

                  const selectedAudio = proposal.selected_fields.word_audio_uri ?? null
                  const selectedIpa = proposal.selected_fields.ipa

                  return groups.map((group, gIdx) => {
                    const colorStyle = getSourceColorStyle(group.sourceId, orderedSourceIds)
                    const hasMultipleAudios = group.items.length > 1

                    if (!hasMultipleAudios) {
                      const pron = group.items[0]
                      const exactMatch =
                        pron.value === selectedIpa &&
                        (pron.audio_uri ?? null) === selectedAudio
                      const ipaOnlyMatch =
                        !pron.audio_uri && Boolean(pron.value) && pron.value === selectedIpa
                      const audioOnlyMatch =
                        !pron.value && Boolean(pron.audio_uri) && pron.audio_uri === selectedAudio
                      const isSelected = exactMatch || ipaOnlyMatch || audioOnlyMatch

                      return (
                        <button
                          key={`${group.key}-${gIdx}`}
                          type="button"
                          onClick={() => onSelectPronunciation(pron)}
                          className={`inline-flex flex-wrap items-center gap-1.5 max-w-full rounded-2xl border px-2.5 py-1 text-xs transition cursor-pointer ${
                            isSelected
                              ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-950 shadow-xs'
                              : `bg-stone-50 dark:bg-stone-800/80 text-stone-700 dark:text-stone-200 ${colorStyle.chipBorder}`
                          }`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${colorStyle.dot}`} />
                          {pron.variant && (
                            <span
                              className={`text-[10px] font-mono uppercase ${
                                isSelected
                                  ? 'text-stone-300 dark:text-stone-600'
                                  : 'text-stone-400 dark:text-stone-500'
                              }`}
                            >
                              {pron.variant}
                            </span>
                          )}
                          <span className="font-mono break-all">{pron.value || '(发音)'}</span>
                          {pron.audio_uri && <Volume2 className="h-3 w-3 opacity-75 shrink-0" />}
                          {group.sourceBadge && (
                            <span
                              className={`rounded border px-1.5 py-0.2 text-[10px] font-medium shrink-0 ${
                                isSelected ? colorStyle.selectedBadge : colorStyle.badge
                              }`}
                            >
                              {group.sourceBadge}
                            </span>
                          )}
                        </button>
                      )
                    }

                    // Multi-audio shared-IPA pill (e.g. UK + US sharing `/ˈrekɔːd $ -ərd/`): single IPA + accent audio buttons
                    const ipaSelected = Boolean(group.value) && group.value === selectedIpa
                    const anyAudioSelected = group.items.some(
                      (item) => item.audio_uri !== null && item.audio_uri === selectedAudio,
                    )

                    return (
                      <div
                        key={`${group.key}-${gIdx}`}
                        className={`inline-flex flex-wrap items-center gap-1 max-w-full rounded-2xl border px-2.5 py-1 text-xs transition ${
                          anyAudioSelected || ipaSelected
                            ? 'border-stone-900 dark:border-stone-200 bg-white dark:bg-stone-900 ring-1 ring-stone-900/15 dark:ring-stone-100/20 shadow-2xs'
                            : `bg-stone-50 dark:bg-stone-800/80 ${colorStyle.chipBorder}`
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => onSelectIpaOnly(group.value)}
                          title="点击仅采用此音标文本（保留当前已选发音音频）"
                          className={`inline-flex items-center gap-1.5 py-0.5 font-mono max-w-full transition cursor-pointer ${
                            ipaSelected
                              ? 'font-semibold text-stone-950 dark:text-stone-50'
                              : 'text-stone-700 dark:text-stone-200 hover:text-stone-950 dark:hover:text-white'
                          }`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${colorStyle.dot}`} />
                          <span className="break-all">{group.value}</span>
                        </button>

                        <div className="inline-flex flex-wrap items-center gap-1 pl-0.5 max-w-full">
                          {group.items.map((cand, aIdx) => {
                            const audioActive =
                              cand.audio_uri !== null && cand.audio_uri === selectedAudio
                            const label = cand.variant
                              ? cand.variant.toUpperCase()
                              : `#${aIdx + 1}`
                            return (
                              <button
                                key={`${group.key}-a-${aIdx}`}
                                type="button"
                                onClick={() => onSelectPronunciation(cand)}
                                title={`选择并播放 ${label} 发音`}
                                className={`inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-mono font-medium transition cursor-pointer ${
                                  audioActive
                                    ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-950'
                                    : 'bg-stone-200/75 dark:bg-stone-700/80 text-stone-700 dark:text-stone-200 hover:bg-stone-300 dark:hover:bg-stone-600'
                                }`}
                              >
                                <span>{label}</span>
                                <Volume2 className="h-2.5 w-2.5" />
                              </button>
                            )
                          })}
                        </div>

                        {group.sourceBadge && (
                          <span
                            className={`rounded border px-1.5 py-0.2 text-[10px] font-medium ${colorStyle.badge}`}
                          >
                            {group.sourceBadge}
                          </span>
                        )}
                      </div>
                    )
                  })
                })()
              ) : !hasOriginalPron ? (
                <span className="text-xs font-mono text-stone-400 dark:text-stone-500">
                  {ipaDraft || '暂无音标候选，可直接在上方输入框手填'}
                </span>
              ) : null}

              {/* Optional Word-Level TTS Fallback (explicit user choice when no native audio is selected) */}
              {proposal.selected_fields.word_audio_uri?.startsWith('tts://') ? (
                <div className="inline-flex items-center gap-1 rounded-full border border-sky-400 dark:border-sky-600 bg-sky-50 dark:bg-sky-950/60 pl-2.5 pr-1.5 py-0.5 text-xs text-sky-900 dark:text-sky-200 shadow-2xs">
                  <button
                    type="button"
                    onClick={onPlayWordAudio}
                    title="重播已合成的单词 TTS 读音 (W)"
                    className="inline-flex items-center gap-1 font-medium cursor-pointer hover:opacity-80"
                  >
                    <Volume2
                      className={`h-3 w-3 text-sky-600 dark:text-sky-400 ${playingTarget === 'word' ? 'animate-pulse' : ''}`}
                    />
                    <span>TTS 单词读音</span>
                  </button>
                  {onClearWordTts && (
                    <button
                      type="button"
                      onClick={onClearWordTts}
                      title="清除单词 TTS 读音（恢复无单词音频）"
                      aria-label="清除单词 TTS 读音"
                      className="rounded-full p-0.5 text-sky-600 dark:text-sky-400 hover:bg-sky-200/70 dark:hover:bg-sky-900/70 cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </div>
              ) : (
                ttsEnabled &&
                !proposal.selected_fields.word_audio_uri &&
                onSynthesizeWordTts && (
                  <button
                    type="button"
                    disabled={synthesizingWordTts}
                    onClick={onSynthesizeWordTts}
                    title="未检测到词典单词音频，可选按当前语种默认音色合成 TTS 单词读音"
                    className="inline-flex items-center gap-1 rounded-full border border-dashed border-sky-300 dark:border-sky-700 bg-sky-50/50 dark:bg-sky-950/30 px-2.5 py-1 text-xs font-medium text-sky-700 dark:text-sky-300 hover:border-sky-400 hover:bg-sky-50 dark:hover:bg-sky-950/60 disabled:opacity-50 transition cursor-pointer"
                  >
                    {synthesizingWordTts ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Volume2 className="h-3 w-3" />
                    )}
                    <span>{synthesizingWordTts ? '合成中...' : '合成单词 TTS'}</span>
                  </button>
                )
              )}
            </div>
          </div>
        </section>

        {/* Prominent Reversible Per-Module On-Demand Dictionary Supplement Bar */}
        {onDemandDicts.length > 0 && (
          <section className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 px-3.5 py-2.5 shadow-2xs flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                按需补充
              </span>
              {onDemandDicts.map((dictOpt) => {
                const availMods = getAvailModulesForDict(dictOpt.id)
                const modState = onDemandModuleState[dictOpt.id] ?? {
                  pronunciations: dictOpt.triggered && availMods.includes('pronunciations'),
                  definitions: dictOpt.triggered && availMods.includes('definitions'),
                  examples: dictOpt.triggered && availMods.includes('examples'),
                }
                const anyActive = availMods.some((m) => modState[m])
                const isLoadingDict = enrichingDictId === dictOpt.id
                const colorStyle = getSourceColorStyle(dictOpt.id, orderedSourceIds)
                const visibleModuleButtons = MODULE_LABELS.filter((m) =>
                  availMods.includes(m.key),
                )

                return (
                  <div
                    key={dictOpt.id}
                    className={`inline-flex items-center rounded-lg border p-0.5 gap-0.5 transition ${
                      anyActive
                        ? 'border-stone-300 dark:border-stone-600 bg-stone-50 dark:bg-stone-800/80'
                        : 'border-stone-200 dark:border-stone-800 bg-stone-50/50 dark:bg-stone-950/40'
                    }`}
                  >
                    <button
                      type="button"
                      disabled={enrichingDictId !== null}
                      onClick={() => onEnrichOnDemand(dictOpt.id, 'all')}
                      title={
                        anyActive
                          ? `点击取消「${dictOpt.label}」全部按需补充并回退`
                          : `点击从「${dictOpt.label}」补充已配置按需模块`
                      }
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition cursor-pointer disabled:opacity-50 ${
                        anyActive
                          ? `${colorStyle.badge} border`
                          : 'text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800'
                      }`}
                    >
                      {isLoadingDict ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : anyActive ? (
                        <Check className="h-3 w-3" />
                      ) : (
                        <Plus className="h-3 w-3" />
                      )}
                      <span>{dictOpt.label}</span>
                    </button>

                    <div className="inline-flex items-center gap-0.5 pl-0.5 pr-0.5">
                      {visibleModuleButtons.map((m) => {
                        const modActive = modState[m.key]
                        return (
                          <button
                            key={m.key}
                            type="button"
                            disabled={enrichingDictId !== null}
                            onClick={() => onEnrichOnDemand(dictOpt.id, m.key)}
                            title={
                              modActive
                                ? `已补充${m.full}，再次点击取消并回退`
                                : `仅补充「${dictOpt.label}」的${m.full}`
                            }
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium transition cursor-pointer disabled:opacity-50 ${
                              modActive
                                ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900'
                                : 'bg-white dark:bg-stone-900 text-stone-500 dark:text-stone-400 border border-stone-200 dark:border-stone-700 hover:text-stone-800 dark:hover:text-stone-200'
                            }`}
                          >
                            {m.short}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )
              })}
            </div>
            <span className="text-[10px] text-stone-400 dark:text-stone-500">
              再次点击可取消补充并回退
            </span>
          </section>
        )}

        {/* Editable Definition Box (Heightened for Comfortable Editing) */}
        <section className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 p-4 shadow-2xs space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <label
                htmlFor="ankiloom-def-input"
                className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400"
              >
                释义微调
              </label>
              {showPosInput && (
                <div className="inline-flex items-center gap-1.5">
                  <input
                    type="text"
                    aria-label="词性 POS"
                    value={posDraft}
                    onChange={(e) => onPosChange(e.target.value)}
                    onBlur={onPosBlur}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
                        e.currentTarget.blur()
                      }
                    }}
                    placeholder="词性 POS..."
                    title={
                      templateMapsPos
                        ? '独立词性字段（已映射至 Anki 模板 selected_fields.pos）'
                        : '可选词性字段（勾选义项时自动同步，可在 YAML 映射 selected_fields.pos）'
                    }
                    className="w-28 sm:w-36 rounded-md border border-stone-200 dark:border-stone-700 bg-stone-50/70 dark:bg-stone-950/60 px-2 py-0.5 font-mono text-xs text-stone-800 dark:text-stone-100 placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:border-stone-400 dark:focus:border-stone-500 focus:bg-white dark:focus:bg-stone-950 focus:outline-none transition"
                  />
                  {templateMapsPos && (
                    <span
                      title="当前 Anki 模板已映射 selected_fields.pos 独立字段"
                      className="hidden sm:inline rounded border border-emerald-200 dark:border-emerald-800/80 bg-emerald-50/80 dark:bg-emerald-950/50 px-1.5 py-0.2 text-[10px] font-medium text-emerald-700 dark:text-emerald-300"
                    >
                      POS
                    </span>
                  )}
                </div>
              )}
            </div>
            <span className="hidden xl:inline text-[11px] text-stone-400 dark:text-stone-500">
              <span className="font-mono">⌘+Enter</span> 放行
            </span>
          </div>
          <DefinitionBuilder
            proposalId={proposal.proposal_id}
            definitionItems={proposal.candidates.definition_items}
            legacyDefinitions={proposal.candidates.definitions}
            orderedSourceIds={orderedSourceIds}
            currentDraft={definitionDraft}
            includePosPrefix={includePosPrefix}
            templateMapsPos={templateMapsPos}
            exampleCountBySenseKey={exampleCountBySenseKey}
            onIncludePosPrefixChange={onIncludePosPrefixChange}
            onSelectedItemsChange={onSelectedDefinitionItemsChange}
            onAutoSyncPos={onAutoSyncPos}
            onApplyDefinition={onApplyStructuredDefinition}
            onOpenRawHtml={onEnsureRawHtmlOpen}
          />
          <textarea
            id="ankiloom-def-input"
            rows={5}
            value={definitionDraft}
            onChange={(e) => onDefinitionChange(e.target.value)}
            onBlur={onDefinitionBlur}
            placeholder="输入或微调该词条释义（必填）..."
            className={`w-full min-h-[124px] resize-y rounded-lg border px-3 py-2.5 text-sm leading-relaxed text-stone-800 dark:text-stone-100 placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:outline-none transition ${
              definitionError
                ? 'border-red-400 bg-red-50/40 dark:bg-red-950/30 ring-2 ring-red-200 dark:ring-red-900'
                : 'border-stone-200 dark:border-stone-700 bg-stone-50/50 dark:bg-stone-950/60 focus:border-stone-400 dark:focus:border-stone-500 focus:bg-white dark:focus:bg-stone-950'
            }`}
          />
          {definitionError && (
            <p className="text-xs text-red-600 dark:text-red-400">
              请先补充释义后再确认放行。
            </p>
          )}
        </section>

        {/* Optional Collapsed-By-Default User-Maintained Extra Fields (Notes / Etymology / Mnemonic) */}
        <ExtraFieldsEditor
          proposalId={proposal.proposal_id}
          mode={proposal.mode}
          fields={extraFieldConfigs}
          drafts={extraDrafts}
          onChange={onExtraFieldChange}
          onBlur={onExtraFieldBlur}
          onRestoreReloomField={onRestoreReloomExtraField}
        />

        {/* Candidate Examples 1-5 */}
        <section className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 px-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                候选例句
              </h2>

              {totalPages > 1 && (
                <div className="inline-flex items-center gap-1 text-xs text-stone-500 dark:text-stone-400">
                  <button
                    type="button"
                    disabled={safePage === 0}
                    onClick={() => onExamplePageChange(safePage - 1)}
                    className="inline-flex items-center gap-0.5 rounded px-1 py-0.5 hover:bg-stone-200/80 dark:hover:bg-stone-800 disabled:opacity-30 cursor-pointer"
                    title="上一页 ([ 或 ←)"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    <span className="kbd-cap">[</span>
                  </button>
                  <span className="font-mono text-[11px] tabular-nums px-0.5">
                    {safePage + 1}/{totalPages}
                  </span>
                  <button
                    type="button"
                    disabled={safePage >= totalPages - 1}
                    onClick={() => onExamplePageChange(safePage + 1)}
                    className="inline-flex items-center gap-0.5 rounded px-1 py-0.5 hover:bg-stone-200/80 dark:hover:bg-stone-800 disabled:opacity-30 cursor-pointer"
                    title="下一页 (] 或 →)"
                  >
                    <span className="kbd-cap">]</span>
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              {hasSelectedSenses && matchedExampleCount > 0 && (
                <button
                  type="button"
                  onClick={onToggleOnlySenseMatchedExamples}
                  title={
                    onlySenseMatchedExamples
                      ? '当前仅显示所选义项的关联例句，点击恢复显示全部（关联例句保持置顶）'
                      : '当前已将所选义项关联例句置顶，点击仅显示关联例句'
                  }
                  className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition cursor-pointer ${
                    onlySenseMatchedExamples
                      ? 'border-indigo-600 bg-indigo-600 text-white dark:border-indigo-400 dark:bg-indigo-400 dark:text-stone-950'
                      : 'border-indigo-200 dark:border-indigo-800/80 bg-indigo-50/80 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100/80 dark:hover:bg-indigo-900/50'
                  }`}
                >
                  <span>仅看所选义项</span>
                  <span className="font-mono tabular-nums">{matchedExampleCount}</span>
                </button>
              )}

              {hasSelectedSenses && matchedExampleCount === 0 && (
                <span className="rounded-full border border-stone-200 dark:border-stone-700 bg-stone-100/80 dark:bg-stone-800/70 px-2 py-0.5 text-[10px] text-stone-500 dark:text-stone-400">
                  {senseFilterFallbackToAll
                    ? '所选义项暂无关联例句，已显示全部'
                    : '所选义项暂无绑定例句'}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              {displayedExamples.length > 1 && (
                <button
                  type="button"
                  onClick={() =>
                    onExampleSortModeChange(exampleSortMode === 'mixed' ? 'grouped' : 'mixed')
                  }
                  title={
                    exampleSortMode === 'mixed'
                      ? '当前按词典穿插混合排序，点击切换为按词典分组'
                      : '当前按词典分组排序，点击切换为多词典穿插混合'
                  }
                  className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 py-1 text-[11px] font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 transition cursor-pointer"
                >
                  {exampleSortMode === 'mixed' ? (
                    <>
                      <Shuffle className="h-3 w-3 text-indigo-500 dark:text-indigo-400" />
                      混合排序
                    </>
                  ) : (
                    <>
                      <Layers className="h-3 w-3 text-stone-400" />
                      按词典分组
                    </>
                  )}
                </button>
              )}

              <button
                type="button"
                disabled={generatingExamples}
                onClick={onGenerateExamples}
                className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 disabled:opacity-50 transition cursor-pointer"
              >
                <Sparkles className="h-3.5 w-3.5 text-amber-500" />
                {generatingExamples ? 'AI 造句中...' : 'AI 现编 3 句'}
                <span className="kbd-cap">G</span>
              </button>
            </div>
          </div>

          {/* Re-loom Original Anki Example Card (Keep Original or Restore with One Click) */}
          {hasOriginalExample && (
            <div
              className={`rounded-xl border p-3 space-y-2 transition ${
                isUsingOriginalExample
                  ? 'border-amber-400 dark:border-amber-600 bg-amber-50/75 dark:bg-amber-950/35 ring-2 ring-amber-400/20'
                  : 'border-stone-200 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-900/60'
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded-full px-2 py-0.2 text-[10px] font-medium ${
                        isUsingOriginalExample
                          ? 'bg-amber-600 text-white dark:bg-amber-500 dark:text-stone-950'
                          : 'bg-stone-200 dark:bg-stone-800 text-stone-700 dark:text-stone-300'
                      }`}
                    >
                      {isUsingOriginalExample ? '原卡例句 · 保持原样' : '原卡例句（已切为新例句）'}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.2 text-[10px] font-medium ${
                        origExAudio
                          ? 'bg-emerald-50 text-emerald-700 border border-emerald-200/80 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/80'
                          : 'bg-stone-100 text-stone-500 border border-stone-200 dark:bg-stone-800 dark:text-stone-400 dark:border-stone-700'
                      }`}
                    >
                      <Volume2 className="h-2.5 w-2.5" />
                      {origExAudio ? '原卡音频' : '原卡无音频'}
                    </span>
                  </div>
                  {origExText && (
                    <p className="text-sm font-medium text-stone-900 dark:text-stone-100 leading-snug break-words">
                      {origExText}
                    </p>
                  )}
                  {origExTrans && (
                    <p className="text-xs text-stone-600 dark:text-stone-300 leading-snug break-words">
                      {origExTrans}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {isUsingOriginalExample ? (
                    <>
                      {origExAudio && (
                        <button
                          type="button"
                          onClick={onReplayPrimary}
                          className="inline-flex items-center gap-1 rounded-md border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-medium text-amber-800 dark:text-amber-200 hover:bg-amber-100/70 dark:hover:bg-amber-900/50 cursor-pointer"
                        >
                          <Volume2 className="h-3 w-3" />
                          重播原音
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => openEditorFor('__custom__', origExText, origExTrans)}
                        className="inline-flex items-center gap-1 rounded-md border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 cursor-pointer"
                      >
                        <Pencil className="h-3 w-3" />
                        修改 / 转 TTS
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={onRestoreReloomExample}
                      className="inline-flex items-center gap-1 rounded-md border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-[11px] font-medium text-amber-800 dark:text-amber-200 hover:bg-amber-50 dark:hover:bg-amber-950/60 cursor-pointer"
                    >
                      <RotateCcw className="h-3 w-3" />
                      恢复原卡例句
                    </button>
                  )}
                </div>
              </div>

              {isUsingOriginalExample && editingExampleKey === '__custom__' && (
                <div className="pt-2 border-t border-amber-200/80 dark:border-amber-800/80 space-y-2">
                  <textarea
                    rows={2}
                    value={editSentence}
                    onChange={(e) => setEditSentence(e.target.value)}
                    placeholder="编辑自定义例句内容..."
                    className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                  />
                  <input
                    type="text"
                    value={editTranslation}
                    onChange={(e) => setEditTranslation(e.target.value)}
                    placeholder="可选：编辑中文释义/译文..."
                    className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-700 dark:text-stone-200 focus:border-stone-400 focus:outline-none"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <select
                      value={editVoice}
                      onChange={(e) => setEditVoice(e.target.value)}
                      className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-mono text-stone-700 dark:text-stone-200"
                    >
                      {voiceOptions.map((v) => (
                        <option key={v} value={v}>
                          {formatVoiceOptionLabel(v, proposal.lang)}
                        </option>
                      ))}
                    </select>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={!editSentence.trim()}
                        onClick={() => onPreviewCustomTts(editSentence, editVoice)}
                        className="inline-flex items-center gap-1 rounded-md border border-sky-300 dark:border-sky-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-[11px] font-medium text-sky-700 dark:text-sky-300 hover:bg-sky-50 dark:hover:bg-sky-950 disabled:opacity-50 cursor-pointer"
                      >
                        <Volume2 className="h-3 w-3" />
                        试听 TTS
                      </button>
                      <button
                        type="button"
                        disabled={!editSentence.trim() || applyingCustom}
                        onClick={() => void handleApplyEdit()}
                        className="inline-flex items-center gap-1 rounded-md bg-stone-900 dark:bg-stone-100 px-2.5 py-1 text-[11px] font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:opacity-50 cursor-pointer"
                      >
                        <Check className="h-3 w-3" />
                        {applyingCustom ? '应用中...' : '应用到卡片'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingExampleKey(null)}
                        className="rounded-md p-1 text-stone-400 hover:text-stone-700 dark:hover:text-stone-200 cursor-pointer"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Custom Applied Example Summary (when edited text differs from candidates) */}
          {hasCustomAppliedExample && (
            <div className="rounded-xl border border-sky-300 dark:border-sky-800 bg-sky-50/70 dark:bg-sky-950/40 p-3 space-y-2">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-1.5">
                    <span className="rounded-full bg-sky-600 text-white px-2 py-0.2 text-[10px] font-medium">
                      {proposal.selected_fields.example_audio_uri?.startsWith('anki://')
                        ? '当前例句（原卡音频）'
                        : proposal.selected_fields.example_audio_uri?.startsWith('mdd://') ||
                            proposal.selected_fields.example_audio_uri?.startsWith('local://')
                          ? '当前例句（原生音频）'
                          : '当前自定义例句（TTS）'}
                    </span>
                  </div>
                  <p className="text-sm font-medium text-stone-900 dark:text-stone-100 leading-snug">
                    {proposal.selected_fields.example_text}
                  </p>
                  {proposal.selected_fields.example_translation && (
                    <p className="text-xs text-stone-600 dark:text-stone-300">
                      {proposal.selected_fields.example_translation}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={onReplayPrimary}
                    className="inline-flex items-center gap-1 rounded-md border border-sky-200 dark:border-sky-800 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-medium text-sky-700 dark:text-sky-300 hover:bg-sky-100/70 dark:hover:bg-sky-900/50 cursor-pointer"
                  >
                    <Volume2 className="h-3 w-3" />
                    重播
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      openEditorFor(
                        '__custom__',
                        proposal.selected_fields.example_text,
                        proposal.selected_fields.example_translation,
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-md border border-sky-200 dark:border-sky-800 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 cursor-pointer"
                  >
                    <Pencil className="h-3 w-3" />
                    修改
                  </button>
                </div>
              </div>

              {editingExampleKey === '__custom__' && (
                <div className="pt-2 border-t border-sky-200/80 dark:border-sky-800/80 space-y-2">
                  <textarea
                    rows={2}
                    value={editSentence}
                    onChange={(e) => setEditSentence(e.target.value)}
                    placeholder="编辑自定义例句内容..."
                    className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 focus:outline-none"
                  />
                  <input
                    type="text"
                    value={editTranslation}
                    onChange={(e) => setEditTranslation(e.target.value)}
                    placeholder="可选：编辑中文释义/译文..."
                    className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-700 dark:text-stone-200 focus:border-stone-400 focus:outline-none"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <select
                      value={editVoice}
                      onChange={(e) => setEditVoice(e.target.value)}
                      className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-mono text-stone-700 dark:text-stone-200"
                    >
                      {voiceOptions.map((v) => (
                        <option key={v} value={v}>
                          {formatVoiceOptionLabel(v, proposal.lang)}
                        </option>
                      ))}
                    </select>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={!editSentence.trim()}
                        onClick={() => onPreviewCustomTts(editSentence, editVoice)}
                        className="inline-flex items-center gap-1 rounded-md border border-sky-300 dark:border-sky-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-[11px] font-medium text-sky-700 dark:text-sky-300 hover:bg-sky-50 dark:hover:bg-sky-950 disabled:opacity-50 cursor-pointer"
                      >
                        <Volume2 className="h-3 w-3" />
                        试听 TTS
                      </button>
                      <button
                        type="button"
                        disabled={!editSentence.trim() || applyingCustom}
                        onClick={() => void handleApplyEdit()}
                        className="inline-flex items-center gap-1 rounded-md bg-stone-900 dark:bg-stone-100 px-2.5 py-1 text-[11px] font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:opacity-50 cursor-pointer"
                      >
                        <Check className="h-3 w-3" />
                        {applyingCustom ? '应用中...' : '应用到卡片'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingExampleKey(null)}
                        className="rounded-md p-1 text-stone-400 hover:text-stone-700 dark:hover:text-stone-200 cursor-pointer"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {visibleExamples.length === 0 ? (
            <div className="rounded-xl border border-dashed border-stone-300 dark:border-stone-700 bg-white/70 dark:bg-stone-900/60 px-6 py-8 text-center text-xs text-stone-500 dark:text-stone-400">
              当前词典无候选例句，按 <span className="kbd-cap mx-1">G</span> 触发 AI 结合语境现编 3 条，或直接放行。
            </div>
          ) : (
            <div className="space-y-2">
              {visibleExamples.map((ex, idx) => {
                const isSelected =
                  !isUsingOriginalExample && proposal.selected_fields.example_text === ex.text
                const isNativeAudio =
                  Boolean(ex.audio_uri) &&
                  (ex.audio_uri!.startsWith('mdd://') || ex.audio_uri!.startsWith('local://'))
                const isBusy = selectingExampleId === ex.id
                const isPlaying = playingTarget === ex.id
                const isEditing = editingExampleKey === ex.id
                const sourceId = ex.source_dict || ex.source
                const sourceBadge = ex.source_label || sourceId
                const colorStyle = getSourceColorStyle(sourceId, orderedSourceIds)
                const isSenseMatched = matchedExampleIds.has(ex.id)

                return (
                  <div
                    key={ex.id}
                    className={`rounded-xl border border-l-[3px] transition ${colorStyle.accentBorder} ${
                      isSelected
                        ? 'border-stone-900 dark:border-stone-200 bg-white dark:bg-stone-900 ring-2 ring-stone-900/10 dark:ring-stone-100/15 shadow-xs'
                        : 'border-stone-200 dark:border-stone-800 bg-white/85 dark:bg-stone-900/80 hover:border-stone-300 dark:hover:border-stone-700 hover:bg-white dark:hover:bg-stone-900'
                    }`}
                  >
                    <div className="p-3 sm:p-3.5 flex flex-col gap-2 sm:flex-row sm:items-start sm:gap-3">
                      <button
                        type="button"
                        onClick={() => onSelectExample(ex)}
                        className="w-full sm:flex-1 min-w-0 text-left flex items-start gap-2.5 sm:gap-3 cursor-pointer"
                      >
                        <span
                          className={`example-num-cap mt-0.5 shrink-0 ${
                            isSelected
                              ? '!bg-stone-900 !text-white !border-stone-900 dark:!bg-stone-100 dark:!text-stone-900 dark:!border-stone-100'
                              : ''
                          }`}
                        >
                          {idx + 1}
                        </span>

                        <div className="flex-1 min-w-0 space-y-1">
                          <p className="text-sm font-medium text-stone-900 dark:text-stone-100 leading-snug break-words">
                            {ex.text}
                          </p>
                          {ex.translation && (
                            <p className="text-xs text-stone-500 dark:text-stone-400 leading-snug break-words">
                              {ex.translation}
                            </p>
                          )}
                        </div>
                      </button>

                      <div className="pl-8 sm:pl-0 shrink-0 flex flex-wrap items-center justify-between gap-1.5 sm:flex-col sm:items-end">
                        <div className="flex flex-wrap items-center sm:justify-end gap-1">
                          {isSenseMatched && (
                            <span className="rounded border border-indigo-200 dark:border-indigo-800/80 bg-indigo-50 dark:bg-indigo-950/60 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700 dark:text-indigo-300">
                              匹配所选义项
                            </span>
                          )}
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${colorStyle.badge}`}
                            title={sourceId}
                          >
                            {sourceBadge}
                          </span>
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              isNativeAudio
                                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200/80 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/80'
                                : 'bg-sky-50 text-sky-700 border border-sky-200/80 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800/80'
                            }`}
                          >
                            <Volume2
                              className={`h-3 w-3 ${isPlaying || isBusy ? 'animate-pulse' : ''}`}
                            />
                            {isBusy ? '合成中...' : isNativeAudio ? '真人原声' : 'TTS 兜底'}
                          </span>
                        </div>

                        {!isNativeAudio && (
                          <button
                            type="button"
                            onClick={() => openEditorFor(ex.id, ex.text, ex.translation ?? '')}
                            title="手动编辑例句并测试选择不同 TTS 音色"
                            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition cursor-pointer ${
                              isEditing
                                ? 'border-sky-400 bg-sky-50 text-sky-800 dark:border-sky-700 dark:bg-sky-950/70 dark:text-sky-200'
                                : 'border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700'
                            }`}
                          >
                            <Pencil className="h-2.5 w-2.5" />
                            {isEditing ? '收起编辑' : '编辑 / 试听 TTS'}
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Inline TTS Sentence Editor for Non-Native-Audio Examples */}
                    {!isNativeAudio && isEditing && (
                      <div className="border-t border-stone-200/80 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-950/50 px-3.5 py-3 rounded-b-xl space-y-2">
                        <div className="flex items-center justify-between text-[11px] text-stone-500 dark:text-stone-400">
                          <span className="font-medium">手动微调例句并测试 TTS 合成音色</span>
                          <span>应用后将同步更新卡片与右侧 Anki 预览</span>
                        </div>
                        <textarea
                          rows={2}
                          autoFocus
                          value={editSentence}
                          onChange={(e) => setEditSentence(e.target.value)}
                          placeholder="输入想要 TTS 合成的例句文本..."
                          className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-800 dark:text-stone-100 focus:border-stone-400 dark:focus:border-stone-500 focus:outline-none"
                        />
                        <input
                          type="text"
                          value={editTranslation}
                          onChange={(e) => setEditTranslation(e.target.value)}
                          placeholder="可选：编辑中文翻译..."
                          className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2.5 py-1.5 text-xs text-stone-700 dark:text-stone-200 focus:border-stone-400 dark:focus:border-stone-500 focus:outline-none"
                        />
                        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                          <div className="flex items-center gap-1.5">
                            <span className="text-[11px] text-stone-500 dark:text-stone-400">
                              TTS 音色：
                            </span>
                            <select
                              aria-label="选择 TTS 合成音色"
                              value={editVoice}
                              onChange={(e) => setEditVoice(e.target.value)}
                              className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] font-mono text-stone-700 dark:text-stone-200 focus:border-stone-400 focus:outline-none"
                            >
                              {voiceOptions.map((voice) => (
                                <option key={voice} value={voice}>
                                  {formatVoiceOptionLabel(voice, proposal.lang)}
                                </option>
                              ))}
                            </select>
                          </div>

                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={!editSentence.trim()}
                              onClick={() => onPreviewCustomTts(editSentence, editVoice)}
                              className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-[11px] font-medium transition cursor-pointer disabled:opacity-50 ${
                                playingTarget === 'tts-preview'
                                  ? 'border-emerald-400 bg-emerald-50 text-emerald-700 dark:border-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300'
                                  : 'border-sky-300 dark:border-sky-700 bg-white dark:bg-stone-900 text-sky-700 dark:text-sky-300 hover:bg-sky-50 dark:hover:bg-sky-950/60'
                              }`}
                            >
                              <Volume2 className="h-3 w-3" />
                              试听 TTS
                            </button>
                            <button
                              type="button"
                              disabled={!editSentence.trim() || applyingCustom}
                              onClick={() => void handleApplyEdit()}
                              className="inline-flex items-center gap-1 rounded-md bg-stone-900 dark:bg-stone-100 px-2.5 py-1 text-[11px] font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:opacity-50 transition cursor-pointer"
                            >
                              <Check className="h-3 w-3" />
                              {applyingCustom ? '应用中...' : '应用到卡片'}
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingExampleKey(null)}
                              className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1 text-[11px] text-stone-500 dark:text-stone-400 hover:bg-stone-100 dark:hover:bg-stone-800 cursor-pointer"
                            >
                              取消
                            </button>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </section>

        {/* Desktop Bottom Action & Keyboard Legend Strip */}
        <footer className="hidden lg:flex flex-wrap items-center justify-between gap-3 border-t border-stone-200/80 dark:border-stone-800 pt-3.5 pb-2 text-xs text-stone-500 dark:text-stone-400">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 text-[11px]">
            <span>
              <span className="kbd-cap mr-1">1-5</span>选句
            </span>
            <span>
              <span className="kbd-cap mr-1">←</span>
              <span className="kbd-cap mr-1">→</span>翻页
            </span>
            <span>
              <span className="kbd-cap mr-1">↑</span>
              <span className="kbd-cap mr-1">↓</span>队列
            </span>
            <span>
              <span className="kbd-cap mr-1">Space</span>重播
            </span>
            <span>
              <span className="kbd-cap mr-1">W</span>单词音
            </span>
            <span>
              <span className="kbd-cap mr-1">R</span>原词典
            </span>
            <span>
              <span className="kbd-cap mr-1">P</span>预览
            </span>
            <span>
              <span className="kbd-cap mr-1">G</span>AI造句
            </span>
          </div>

          <div className="flex items-center gap-2 ml-auto">
            <button
              type="button"
              onClick={onSkip}
              className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-3 py-1.5 text-xs font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-800 transition cursor-pointer"
            >
              <FastForward className="h-3.5 w-3.5" />
              跳过
              <span className="kbd-cap">S</span>
            </button>
            <button
              type="button"
              onClick={onApprove}
              className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 dark:bg-stone-100 px-3.5 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white transition cursor-pointer"
            >
              <Check className="h-3.5 w-3.5" />
              {proposal.status === 'APPROVED' ? '保存并下一词' : '确认并下一词'}
              <span className="kbd-cap !bg-stone-700 !border-stone-600 !text-stone-100 dark:!bg-stone-300 dark:!border-stone-400 dark:!text-stone-900">
                Enter
              </span>
            </button>
          </div>
        </footer>
        </div>
      </div>

      {/* Mobile / Tablet (<1024px) Sticky Thumb Action Bar */}
      <div className="lg:hidden shrink-0 border-t border-stone-200 dark:border-stone-800 bg-white/95 dark:bg-stone-900/95 backdrop-blur px-3 pt-2 pb-[max(0.6rem,env(safe-area-inset-bottom))] flex items-center gap-2">
        <button
          type="button"
          onClick={onSkip}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 px-3.5 py-2.5 text-xs font-medium text-stone-700 dark:text-stone-200 active:scale-[0.98] transition cursor-pointer"
        >
          <FastForward className="h-4 w-4" />
          跳过
        </button>
        <button
          type="button"
          onClick={onReplayPrimary}
          title="播音（优先例句，无例句时播单词）"
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 px-3.5 py-2.5 text-xs font-medium text-stone-700 dark:text-stone-200 active:scale-[0.98] transition cursor-pointer"
        >
          <Volume2 className="h-4 w-4" />
          播音
        </button>
        <button
          type="button"
          onClick={onApprove}
          className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl bg-stone-900 dark:bg-stone-100 px-4 py-2.5 text-xs font-semibold text-white dark:text-stone-900 active:scale-[0.99] transition cursor-pointer"
        >
          <Check className="h-4 w-4" />
          {proposal.status === 'APPROVED' ? '保存并下一词' : '确认并下一词'}
        </button>
      </div>
    </main>
  )
}
