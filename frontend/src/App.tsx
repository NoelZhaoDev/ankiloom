import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  mediaStreamUrl,
  subscribeProposalStream,
  type AnkiStatus,
  type CardProposal,
  type ExampleCandidate,
  type IntakeSummary,
  type PronunciationCandidate,
  type RawHtmlEntry,
} from './api/client'
import { IntakeModal } from './components/IntakeModal'
import { RawHtmlDrawer } from './components/RawHtmlDrawer'
import { ReviewStage } from './components/ReviewStage'
import { SettingsDrawer } from './components/SettingsDrawer'
import { TopBar } from './components/TopBar'
import { useHotkeys } from './hooks/useHotkeys'

const PAGE_SIZE = 5

export default function App() {
  const [queue, setQueue] = useState<CardProposal[]>([])
  const [currentIndex, setCurrentIndex] = useState(0)
  const [approvedCount, setApprovedCount] = useState(0)
  const [ankiStatus, setAnkiStatus] = useState<AnkiStatus | null>(null)
  const [loading, setLoading] = useState(true)

  const [definitionDraft, setDefinitionDraft] = useState('')
  const [definitionError, setDefinitionError] = useState(false)
  const [examplePage, setExamplePage] = useState(0)

  const [intakeOpen, setIntakeOpen] = useState(false)
  const [settingsDrawerOpen, setSettingsDrawerOpen] = useState(false)
  const [rawDrawerOpen, setRawDrawerOpen] = useState(false)
  const [rawEntries, setRawEntries] = useState<RawHtmlEntry[]>([])
  const [rawLoading, setRawLoading] = useState(false)

  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [generatingExamples, setGeneratingExamples] = useState(false)
  const [enrichingDictId, setEnrichingDictId] = useState<string | null>(null)
  const [selectingExampleId, setSelectingExampleId] = useState<string | null>(null)
  const [playingTarget, setPlayingTarget] = useState<string | null>(null)
  const [toast, setToast] = useState<{ kind: 'info' | 'warn' | 'error'; text: string } | null>(
    null,
  )

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const currentProposal = queue[currentIndex] ?? null

  const showToast = useCallback((text: string, kind: 'info' | 'warn' | 'error' = 'info') => {
    setToast({ kind, text })
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current)
    }
    toastTimerRef.current = window.setTimeout(() => setToast(null), 4200)
  }, [])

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

  const refreshAnkiStatus = useCallback(async () => {
    try {
      const status = await api.getAnkiStatus()
      setAnkiStatus(status)
    } catch {
      setAnkiStatus({
        online: false,
        connect_url: 'http://127.0.0.1:8765',
        error_code: 'E-ANKI-OFF',
        message: 'AnkiConnect 未连接',
      })
    }
  }, [])

  const refreshQueue = useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.listProposals()
      const reviewable = res.items.filter(
        (p) => p.status === 'PENDING' || p.status === 'ENRICHED' || p.status === 'ERROR',
      )
      setQueue(reviewable)
      setApprovedCount(res.counts.approved)
      setCurrentIndex((prev) => Math.min(prev, Math.max(0, reviewable.length - 1)))
    } catch (err) {
      showToast(err instanceof Error ? err.message : '队列加载失败', 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])

  useEffect(() => {
    refreshQueue()
    refreshAnkiStatus()
  }, [refreshQueue, refreshAnkiStatus])

  // Fast-path enrich when current proposal is still PENDING + subscribe SSE slow updates
  useEffect(() => {
    if (!currentProposal) {
      setDefinitionDraft('')
      setRawEntries([])
      return
    }
    const pid = currentProposal.proposal_id
    setDefinitionDraft(currentProposal.selected_fields.definition)
    setDefinitionError(false)
    setExamplePage(0)

    if (currentProposal.parser_trace.open_raw_html) {
      setRawDrawerOpen(true)
    }

    let cancelled = false
    if (currentProposal.status === 'PENDING') {
      api
        .getProposal(pid)
        .then((enriched) => {
          if (cancelled) return
          setQueue((prev) => prev.map((item) => (item.proposal_id === pid ? enriched : item)))
          setDefinitionDraft(enriched.selected_fields.definition)
          if (enriched.parser_trace.open_raw_html) {
            setRawDrawerOpen(true)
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
        setRawDrawerOpen(true)
      }
    })

    return () => {
      cancelled = true
      unsubscribe()
    }
  }, [currentProposal?.proposal_id])

  // Load raw HTML lazily when drawer is opened
  useEffect(() => {
    if (!rawDrawerOpen || !currentProposal) return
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
  }, [rawDrawerOpen, currentProposal?.proposal_id])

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

  const handleDefinitionBlur = useCallback(async () => {
    if (!currentProposal) return
    if (definitionDraft === currentProposal.selected_fields.definition) return
    try {
      await patchCurrent({ definition: definitionDraft })
    } catch {
      // Saved again before approve
    }
  }, [currentProposal, definitionDraft, patchCurrent])

  const handleSelectPronunciation = useCallback(
    async (pron: PronunciationCandidate) => {
      if (!currentProposal) return
      try {
        const updated = await patchCurrent({
          ipa: pron.value,
          word_audio_uri: pron.audio_uri,
        })
        if (updated?.selected_fields.word_audio_uri) {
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
      showToast('当前词条暂无单词音频', 'warn')
      return
    }
    playAudioUri(uri, 'word', currentProposal.selected_fields.headword, currentProposal.lang)
  }, [currentProposal, playAudioUri, showToast])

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

  const handleGenerateExamples = useCallback(async () => {
    if (!currentProposal || generatingExamples) return
    setGeneratingExamples(true)
    try {
      const updated = await api.generateExamples(currentProposal.proposal_id)
      setQueue((prev) =>
        prev.map((item) => (item.proposal_id === updated.proposal_id ? updated : item)),
      )
      const lastPage = Math.max(0, Math.ceil(updated.candidates.examples.length / PAGE_SIZE) - 1)
      setExamplePage(lastPage)
      showToast('已生成 3 条新候选例句')
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'AI 造句失败', 'error')
    } finally {
      setGeneratingExamples(false)
    }
  }, [currentProposal, generatingExamples, showToast])

  const advanceQueueAfterRemoval = useCallback((removedId: string) => {
    setQueue((prev) => {
      const next = prev.filter((item) => item.proposal_id !== removedId)
      setCurrentIndex((idx) => Math.min(idx, Math.max(0, next.length - 1)))
      return next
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
      if (definitionDraft !== currentProposal.selected_fields.definition) {
        await api.patchProposal(pid, { definition: definitionDraft })
      }
      await api.approveProposal(pid)
      advanceQueueAfterRemoval(pid)
      setApprovedCount((c) => c + 1)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '确认失败', 'error')
    }
  }, [advanceQueueAfterRemoval, currentProposal, definitionDraft, showToast])

  const handleSkip = useCallback(async () => {
    if (!currentProposal) return
    const pid = currentProposal.proposal_id
    try {
      await api.skipProposal(pid)
      advanceQueueAfterRemoval(pid)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '跳过失败', 'error')
    }
  }, [advanceQueueAfterRemoval, currentProposal, showToast])

  const handleImported = useCallback(
    async (summary: IntakeSummary) => {
      showToast(summary.message, summary.skipped_duplicate_count > 0 ? 'warn' : 'info')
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
      const summary = await api.pushToAnki()
      showToast(
        summary.message,
        summary.failed_count > 0 || summary.error_code ? 'warn' : 'info',
      )
      await refreshQueue()
      await refreshAnkiStatus()
    } catch (err) {
      showToast(err instanceof Error ? err.message : '推送至 Anki 失败', 'warn')
      await refreshAnkiStatus()
    } finally {
      setBusyAction(null)
    }
  }, [refreshAnkiStatus, refreshQueue, showToast])

  const handleExportSnapshot = useCallback(async () => {
    setBusyAction('snapshot')
    try {
      const res = await api.exportSnapshot()
      showToast(res.message || `快照已导出：${res.filename}`)
    } catch (err) {
      showToast(err instanceof Error ? err.message : '导出快照失败', 'warn')
    } finally {
      setBusyAction(null)
    }
  }, [showToast])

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

  const handleEnrichOnDemand = useCallback(
    async (dictId: string) => {
      if (!currentProposal || enrichingDictId) return
      setEnrichingDictId(dictId)
      try {
        const res = await api.enrichProposalWithDict(currentProposal.proposal_id, dictId)
        setQueue((prev) =>
          prev.map((item) =>
            item.proposal_id === res.proposal.proposal_id ? res.proposal : item,
          ),
        )
        if (res.added_count > 0) {
          showToast(`已从「${res.dict_label}」补充 ${res.added_count} 条候选`)
        } else {
          showToast(`「${res.dict_label}」未查到新的补充候选`, 'warn')
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '按需词典补充失败', 'error')
      } finally {
        setEnrichingDictId(null)
      }
    },
    [currentProposal, enrichingDictId, showToast],
  )

  const handleConfigReloaded = useCallback(
    async (message: string) => {
      showToast(message)
      await refreshAnkiStatus()
      if (currentProposal) {
        try {
          const refreshed = await api.getProposal(currentProposal.proposal_id)
          setQueue((prev) =>
            prev.map((item) => (item.proposal_id === refreshed.proposal_id ? refreshed : item)),
          )
        } catch {
          // Non-fatal
        }
      }
    },
    [currentProposal, refreshAnkiStatus, showToast],
  )

  const hotkeyHandlers = useMemo(
    () => ({
      disabled: intakeOpen || settingsDrawerOpen,
      onSelectExample: (localIdx: number) => {
        if (!currentProposal) return
        const target = currentProposal.candidates.examples[examplePage * PAGE_SIZE + localIdx]
        if (target) handleSelectExample(target)
      },
      onReplayPrimary: handleReplayPrimary,
      onReplayWord: handlePlayWordAudio,
      onToggleRawHtml: () => setRawDrawerOpen((v) => !v),
      onGenerateExamples: handleGenerateExamples,
      onApprove: handleApprove,
      onSkip: handleSkip,
      onEscape: () => {
        if (settingsDrawerOpen) {
          setSettingsDrawerOpen(false)
        } else if (intakeOpen) {
          setIntakeOpen(false)
        } else if (document.activeElement instanceof HTMLElement) {
          document.activeElement.blur()
        } else if (rawDrawerOpen) {
          setRawDrawerOpen(false)
        }
      },
      onPrevExamplePage: () => setExamplePage((p) => Math.max(0, p - 1)),
      onNextExamplePage: () => {
        if (!currentProposal) return
        const maxPage = Math.max(
          0,
          Math.ceil(currentProposal.candidates.examples.length / PAGE_SIZE) - 1,
        )
        setExamplePage((p) => Math.min(maxPage, p + 1))
      },
    }),
    [
      currentProposal,
      examplePage,
      handleApprove,
      handleGenerateExamples,
      handlePlayWordAudio,
      handleReplayPrimary,
      handleSelectExample,
      handleSkip,
      intakeOpen,
      rawDrawerOpen,
      settingsDrawerOpen,
    ],
  )

  useHotkeys(hotkeyHandlers)

  return (
    <div className="h-full flex flex-col bg-stone-50 text-stone-900">
      <TopBar
        mode={currentProposal?.mode ?? 'create'}
        currentIndex={currentIndex}
        queueTotal={queue.length}
        approvedCount={approvedCount}
        ankiStatus={ankiStatus}
        busyAction={busyAction}
        onOpenIntake={() => setIntakeOpen(true)}
        onPullFlagged={handlePullFlagged}
        onPushAnki={handlePushAnki}
        onExportSnapshot={handleExportSnapshot}
        onOpenSettings={() => setSettingsDrawerOpen(true)}
      />

      <div className="flex-1 min-h-0 flex overflow-hidden">
        <ReviewStage
          proposal={currentProposal}
          loading={loading}
          definitionDraft={definitionDraft}
          definitionError={definitionError}
          examplePage={examplePage}
          playingTarget={playingTarget}
          generatingExamples={generatingExamples}
          enrichingDictId={enrichingDictId}
          selectingExampleId={selectingExampleId}
          rawDrawerOpen={rawDrawerOpen}
          onDefinitionChange={(val) => {
            setDefinitionDraft(val)
            if (definitionError && val.trim()) setDefinitionError(false)
          }}
          onDefinitionBlur={handleDefinitionBlur}
          onSelectPronunciation={handleSelectPronunciation}
          onPlayWordAudio={handlePlayWordAudio}
          onSelectExample={handleSelectExample}
          onExamplePageChange={setExamplePage}
          onGenerateExamples={handleGenerateExamples}
          onEnrichOnDemand={handleEnrichOnDemand}
          onToggleRawDrawer={() => setRawDrawerOpen((v) => !v)}
          onApprove={handleApprove}
          onSkip={handleSkip}
          onOpenIntake={() => setIntakeOpen(true)}
          onResolveConflict={handleResolveConflict}
        />

        <RawHtmlDrawer
          open={rawDrawerOpen}
          loading={rawLoading}
          entries={rawEntries}
          onClose={() => setRawDrawerOpen(false)}
        />
      </div>

      <IntakeModal
        open={intakeOpen}
        defaultLang={currentProposal?.lang ?? 'en'}
        ankiOnline={ankiStatus?.online ?? false}
        onRefreshAnkiStatus={refreshAnkiStatus}
        onClose={() => setIntakeOpen(false)}
        onImported={handleImported}
      />

      <SettingsDrawer
        open={settingsDrawerOpen}
        activeLangHint={currentProposal?.lang}
        onClose={() => setSettingsDrawerOpen(false)}
        onConfigReloaded={handleConfigReloaded}
      />

      {toast && (
        <div className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50">
          <div
            className={`rounded-lg px-4 py-2 text-xs font-medium shadow-lg border ${
              toast.kind === 'error'
                ? 'bg-red-600 text-white border-red-700'
                : toast.kind === 'warn'
                  ? 'bg-amber-50 text-amber-900 border-amber-300'
                  : 'bg-stone-900 text-white border-stone-800'
            }`}
          >
            {toast.text}
          </div>
        </div>
      )}
    </div>
  )
}
