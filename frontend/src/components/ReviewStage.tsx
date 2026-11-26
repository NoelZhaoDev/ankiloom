import {
  AlertTriangle,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  FastForward,
  Loader2,
  Plus,
  Sparkles,
  Volume2,
} from 'lucide-react'
import type {
  CardProposal,
  ExampleCandidate,
  PronunciationCandidate,
} from '../api/client'

interface ReviewStageProps {
  proposal: CardProposal | null
  loading: boolean
  definitionDraft: string
  definitionError: boolean
  examplePage: number
  playingTarget: string | null
  generatingExamples: boolean
  enrichingDictId: string | null
  selectingExampleId: string | null
  rawDrawerOpen: boolean
  onDefinitionChange: (val: string) => void
  onDefinitionBlur: () => void
  onSelectPronunciation: (p: PronunciationCandidate) => void
  onPlayWordAudio: () => void
  onSelectExample: (ex: ExampleCandidate) => void
  onExamplePageChange: (page: number) => void
  onGenerateExamples: () => void
  onEnrichOnDemand: (dictId: string) => void
  onToggleRawDrawer: () => void
  onApprove: () => void
  onSkip: () => void
  onOpenIntake: () => void
  onResolveConflict: (action: 'recreate' | 'skip' | 'update_whitelist') => void
}

const PAGE_SIZE = 5

export function ReviewStage({
  proposal,
  loading,
  definitionDraft,
  definitionError,
  examplePage,
  playingTarget,
  generatingExamples,
  enrichingDictId,
  selectingExampleId,
  rawDrawerOpen,
  onDefinitionChange,
  onDefinitionBlur,
  onSelectPronunciation,
  onPlayWordAudio,
  onSelectExample,
  onExamplePageChange,
  onGenerateExamples,
  onEnrichOnDemand,
  onToggleRawDrawer,
  onApprove,
  onSkip,
  onOpenIntake,
  onResolveConflict,
}: ReviewStageProps) {
  if (loading && !proposal) {
    return (
      <main className="flex-1 flex items-center justify-center p-8">
        <div className="text-sm text-stone-400">正在加载待审词条...</div>
      </main>
    )
  }

  if (!proposal) {
    return (
      <main className="flex-1 flex items-center justify-center p-8">
        <div className="max-w-md text-center space-y-4">
          <div className="mx-auto h-12 w-12 rounded-2xl bg-stone-200/70 flex items-center justify-center text-stone-500">
            <Check className="h-6 w-6" />
          </div>
          <div className="space-y-1">
            <h1 className="text-lg font-semibold text-stone-800">待审队列已清空</h1>
            <p className="text-xs text-stone-500 leading-relaxed">
              点击右上角「导入/粘贴」投入一批新词，或点击「拉取返工旗标」从 Anki 拉回待优化旧卡。
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenIntake}
            className="inline-flex items-center gap-2 rounded-lg bg-stone-900 px-4 py-2 text-xs font-medium text-white hover:bg-stone-800 transition cursor-pointer"
          >
            导入新词开始审核
          </button>
        </div>
      </main>
    )
  }

  const allExamples = proposal.candidates.examples
  const totalPages = Math.max(1, Math.ceil(allExamples.length / PAGE_SIZE))
  const safePage = Math.min(examplePage, totalPages - 1)
  const visibleExamples = allExamples.slice(
    safePage * PAGE_SIZE,
    safePage * PAGE_SIZE + PAGE_SIZE,
  )

  const rawRowEntries = Object.entries(proposal.raw_row).filter(
    ([, v]) => v !== null && v !== undefined && String(v).trim() !== '',
  )

  return (
    <main className="flex-1 overflow-y-auto px-6 py-5">
      <div className="mx-auto max-w-3xl space-y-5">
        {/* Error / Conflict Banner (E-ANKI-404 / E-ANKI-DUP) */}
        {(proposal.error_code === 'E-ANKI-404' || proposal.error_code === 'E-ANKI-DUP') && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-xs text-red-800">
              <AlertTriangle className="h-4 w-4 shrink-0 text-red-600" />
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
                className="rounded border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100 cursor-pointer"
              >
                跳过
              </button>
            </div>
          </div>
        )}

        {/* Parser Warnings (e.g. E-LLM-FMT / E-LLM-URI) */}
        {proposal.parser_trace.warnings.length > 0 && (
          <div className="rounded-lg border border-amber-200 bg-amber-50/80 px-3.5 py-2 text-xs text-amber-800 flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
            <span className="truncate">{proposal.parser_trace.warnings[0]}</span>
          </div>
        )}

        {/* Headword + Pronunciation + Word Audio */}
        <section className="rounded-xl border border-stone-200 bg-white p-5 shadow-2xs space-y-3.5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h1 className="text-3xl font-bold tracking-tight text-stone-900">
                  {proposal.selected_fields.headword}
                </h1>
                <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[11px] font-mono uppercase text-stone-500">
                  {proposal.lang}
                </span>
                {proposal.context_hint && (
                  <span className="rounded-full bg-amber-50 border border-amber-200/80 px-2.5 py-0.5 text-xs text-amber-800">
                    语境：{proposal.context_hint}
                  </span>
                )}
              </div>

              {rawRowEntries.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {rawRowEntries.map(([k, v]) => (
                    <span
                      key={k}
                      className="rounded bg-stone-50 border border-stone-200/80 px-2 py-0.5 text-[11px] text-stone-500"
                    >
                      <span className="font-mono text-stone-400">{k}:</span> {String(v)}
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onPlayWordAudio}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                  playingTarget === 'word'
                    ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                    : 'border-stone-200 bg-stone-50 text-stone-700 hover:bg-stone-100'
                }`}
              >
                <Volume2 className="h-3.5 w-3.5" />
                单词发音
                <span className="kbd-cap">W</span>
              </button>

              <button
                type="button"
                onClick={onToggleRawDrawer}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                  rawDrawerOpen
                    ? 'border-stone-400 bg-stone-100 text-stone-900'
                    : 'border-stone-200 bg-white text-stone-600 hover:bg-stone-50'
                }`}
              >
                <BookOpen className="h-3.5 w-3.5" />
                原词典
                <span className="kbd-cap">R</span>
              </button>
            </div>
          </div>

          {/* IPA / Accent Switcher */}
          <div className="flex flex-wrap items-center gap-2 pt-0.5">
            {proposal.candidates.pronunciations.length > 0 ? (
              proposal.candidates.pronunciations.slice(0, 8).map((pron, idx) => {
                const isSelected =
                  pron.value === proposal.selected_fields.ipa &&
                  (pron.audio_uri ?? null) === (proposal.selected_fields.word_audio_uri ?? null)
                const sourceBadge = pron.source_label || pron.source_dict || pron.source
                return (
                  <button
                    key={`${pron.source_dict || pron.source}-${idx}`}
                    type="button"
                    onClick={() => onSelectPronunciation(pron)}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition cursor-pointer ${
                      isSelected
                        ? 'border-stone-900 bg-stone-900 text-white'
                        : 'border-stone-200 bg-stone-50 text-stone-700 hover:border-stone-300'
                    }`}
                  >
                    {pron.variant && (
                      <span
                        className={`text-[10px] font-mono uppercase ${
                          isSelected ? 'text-stone-300' : 'text-stone-400'
                        }`}
                      >
                        {pron.variant}
                      </span>
                    )}
                    <span className="font-mono">{pron.value || '(发音)'}</span>
                    {pron.audio_uri && <Volume2 className="h-3 w-3 opacity-75" />}
                    {sourceBadge && (
                      <span
                        className={`rounded px-1 py-0.2 text-[10px] font-medium ${
                          isSelected
                            ? 'bg-white/15 text-stone-200'
                            : 'bg-stone-200/70 text-stone-500'
                        }`}
                      >
                        {sourceBadge}
                      </span>
                    )}
                  </button>
                )
              })
            ) : (
              <span className="text-xs font-mono text-stone-400">
                {proposal.selected_fields.ipa || '暂无音标候选'}
              </span>
            )}
          </div>
        </section>

        {/* Editable Definition Box */}
        <section className="rounded-xl border border-stone-200 bg-white p-4 shadow-2xs space-y-2">
          <div className="flex items-center justify-between">
            <label
              htmlFor="ankiloom-def-input"
              className="text-xs font-semibold uppercase tracking-wider text-stone-500"
            >
              释义微调
            </label>
            <span className="text-[11px] text-stone-400">
              编辑时自动屏蔽单字母热键 · <span className="font-mono">⌘+Enter</span> 全局放行
            </span>
          </div>
          <textarea
            id="ankiloom-def-input"
            rows={2}
            value={definitionDraft}
            onChange={(e) => onDefinitionChange(e.target.value)}
            onBlur={onDefinitionBlur}
            placeholder="输入或微调该词条释义（必填）..."
            className={`w-full rounded-lg border px-3 py-2 text-sm text-stone-800 placeholder:text-stone-400 focus:outline-none transition ${
              definitionError
                ? 'border-red-400 bg-red-50/40 ring-2 ring-red-200'
                : 'border-stone-200 bg-stone-50/50 focus:border-stone-400 focus:bg-white'
            }`}
          />
          {definitionError && (
            <p className="text-xs text-red-600">请先补充释义后再确认放行。</p>
          )}
        </section>

        {/* Candidate Examples 1-5 */}
        <section className="space-y-2.5">
          <div className="flex items-center justify-between px-0.5">
            <div className="flex items-center gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-stone-500">
                候选例句（按 1–5 选句并试听）
              </h2>
              {totalPages > 1 && (
                <div className="inline-flex items-center gap-1 text-xs text-stone-500">
                  <button
                    type="button"
                    disabled={safePage === 0}
                    onClick={() => onExamplePageChange(safePage - 1)}
                    className="rounded p-0.5 hover:bg-stone-200 disabled:opacity-30 cursor-pointer"
                    title="上一批 ["
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </button>
                  <span className="font-mono text-[11px]">
                    {safePage + 1}/{totalPages}
                  </span>
                  <button
                    type="button"
                    disabled={safePage >= totalPages - 1}
                    onClick={() => onExamplePageChange(safePage + 1)}
                    className="rounded p-0.5 hover:bg-stone-200 disabled:opacity-30 cursor-pointer"
                    title="下一批 ]"
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
            </div>

            <button
              type="button"
              disabled={generatingExamples}
              onClick={onGenerateExamples}
              className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50 transition cursor-pointer"
            >
              <Sparkles className="h-3.5 w-3.5 text-amber-500" />
              {generatingExamples ? 'AI 造句中...' : 'AI 现编 3 句'}
              <span className="kbd-cap">G</span>
            </button>
          </div>

          {visibleExamples.length === 0 ? (
            <div className="rounded-xl border border-dashed border-stone-300 bg-white/70 px-6 py-8 text-center text-xs text-stone-500">
              当前词典无候选例句，按 <span className="kbd-cap mx-1">G</span> 触发 AI 结合语境现编 3 条，或直接放行。
            </div>
          ) : (
            <div className="space-y-2">
              {visibleExamples.map((ex, idx) => {
                const isSelected = proposal.selected_fields.example_text === ex.text
                const isNativeAudio =
                  Boolean(ex.audio_uri) &&
                  (ex.audio_uri!.startsWith('mdd://') || ex.audio_uri!.startsWith('local://'))
                const isBusy = selectingExampleId === ex.id
                const isPlaying = playingTarget === ex.id

                return (
                  <button
                    key={ex.id}
                    type="button"
                    onClick={() => onSelectExample(ex)}
                    className={`w-full text-left rounded-xl border p-3.5 transition flex items-start gap-3 cursor-pointer ${
                      isSelected
                        ? 'border-stone-900 bg-white ring-2 ring-stone-900/10 shadow-xs'
                        : 'border-stone-200 bg-white/80 hover:border-stone-300 hover:bg-white'
                    }`}
                  >
                    <span
                      className={`kbd-cap mt-0.5 shrink-0 ${
                        isSelected ? '!bg-stone-900 !text-white !border-stone-900' : ''
                      }`}
                    >
                      {idx + 1}
                    </span>

                    <div className="flex-1 min-w-0 space-y-1">
                      <p className="text-sm font-medium text-stone-900 leading-snug">{ex.text}</p>
                      {ex.translation && (
                        <p className="text-xs text-stone-500 leading-snug">{ex.translation}</p>
                      )}
                    </div>

                    <div className="shrink-0 flex flex-col items-end gap-1">
                      <div className="flex items-center gap-1.5">
                        <span
                          className="rounded bg-stone-100 border border-stone-200/80 px-1.5 py-0.5 text-[10px] font-medium text-stone-600"
                          title={ex.source_dict || ex.source}
                        >
                          {ex.source_label || ex.source_dict || ex.source}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            isNativeAudio
                              ? 'bg-emerald-50 text-emerald-700 border border-emerald-200/80'
                              : 'bg-sky-50 text-sky-700 border border-sky-200/80'
                          }`}
                        >
                          <Volume2
                            className={`h-3 w-3 ${isPlaying || isBusy ? 'animate-pulse' : ''}`}
                          />
                          {isBusy ? '合成中...' : isNativeAudio ? '真人原声' : 'TTS 兜底'}
                        </span>
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>
          )}

          {/* On-Demand Dictionary Supplement Bar (Spec V1.1 §3.1) */}
          {proposal.available_on_demand_dicts && proposal.available_on_demand_dicts.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <span className="text-[11px] text-stone-400 mr-0.5">按需补充：</span>
              {proposal.available_on_demand_dicts.map((dictOpt) => {
                const isLoadingDict = enrichingDictId === dictOpt.id
                return (
                  <button
                    key={dictOpt.id}
                    type="button"
                    disabled={enrichingDictId !== null}
                    onClick={() => onEnrichOnDemand(dictOpt.id)}
                    className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition cursor-pointer disabled:opacity-50 ${
                      dictOpt.triggered
                        ? 'border-emerald-200 bg-emerald-50/70 text-emerald-700 hover:bg-emerald-100/70'
                        : 'border-stone-200 bg-white text-stone-600 hover:border-stone-300 hover:bg-stone-50'
                    }`}
                  >
                    {isLoadingDict ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : dictOpt.triggered ? (
                      <Check className="h-3 w-3" />
                    ) : (
                      <Plus className="h-3 w-3" />
                    )}
                    {dictOpt.label}
                  </button>
                )
              })}
            </div>
          )}
        </section>

        {/* Bottom Action & Keyboard Legend Strip */}
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-stone-200/80 pt-3.5 text-xs text-stone-500">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              <span className="kbd-cap mr-1">1-5</span>选句试听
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
              <span className="kbd-cap mr-1">G</span>AI造句
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onSkip}
              className="inline-flex items-center gap-1.5 rounded-lg border border-stone-200 bg-white px-3 py-1.5 text-xs font-medium text-stone-600 hover:bg-stone-100 transition cursor-pointer"
            >
              <FastForward className="h-3.5 w-3.5" />
              跳过
              <span className="kbd-cap">S</span>
            </button>
            <button
              type="button"
              onClick={onApprove}
              className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-stone-800 transition cursor-pointer"
            >
              <Check className="h-3.5 w-3.5" />
              确认并下一词
              <span className="kbd-cap !bg-stone-700 !border-stone-600 !text-stone-100">
                Enter
              </span>
            </button>
          </div>
        </footer>
      </div>
    </main>
  )
}
