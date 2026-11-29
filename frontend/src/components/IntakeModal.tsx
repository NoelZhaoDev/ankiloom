import { useEffect, useRef, useState, type ClipboardEvent, type KeyboardEvent } from 'react'
import { AlertTriangle, FileSpreadsheet, RefreshCw, Upload, X } from 'lucide-react'
import { api, type IntakeSummary } from '../api/client'

type ApiErrorWithDetail = Error & {
  status?: number
  detail?: { error_code?: string; message?: string } | string
}

function isAnkiOfflineError(err: unknown): boolean {
  if (!(err instanceof Error)) return false
  const typed = err as ApiErrorWithDetail
  if (
    typeof typed.detail === 'object' &&
    typed.detail !== null &&
    typed.detail.error_code === 'E-ANKI-OFF'
  ) {
    return true
  }
  return typed.status === 503
}

function extractTsvFromHtmlTable(html: string): string | null {
  if (!html || !/<tr[\s>]/i.test(html)) return null
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const rows = Array.from(doc.querySelectorAll('tr'))
  if (rows.length === 0) return null
  const lines = rows
    .map((tr) =>
      Array.from(tr.querySelectorAll('th, td'))
        .map((cell) => (cell.textContent ?? '').replace(/\s+/g, ' ').trim())
        .join('\t')
        .trimEnd(),
    )
    .filter((line) => line.trim().length > 0)
  return lines.some((line) => line.includes('\t')) ? lines.join('\n') : null
}

interface IntakeModalProps {
  open: boolean
  defaultLang: string
  ankiOnline: boolean
  demoWordsByLang?: Record<string, string[]>
  onRefreshAnkiStatus: () => Promise<void> | void
  onClose: () => void
  onImported: (summary: IntakeSummary) => void
}

type OfflinePendingAction = { kind: 'paste' } | { kind: 'file'; file: File }

export function IntakeModal({
  open,
  defaultLang,
  ankiOnline,
  demoWordsByLang,
  onRefreshAnkiStatus,
  onClose,
  onImported,
}: IntakeModalProps) {
  const [tab, setTab] = useState<'paste' | 'file'>('paste')
  const [lang, setLang] = useState(defaultLang || 'en')
  const [pasteText, setPasteText] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [offlinePending, setOfflinePending] = useState<OfflinePendingAction | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const onRefreshRef = useRef(onRefreshAnkiStatus)
  onRefreshRef.current = onRefreshAnkiStatus

  useEffect(() => {
    if (open) {
      setError(null)
      setOfflinePending(null)
      void onRefreshRef.current()
    }
  }, [open])

  if (!open) return null

  const activeDemoWords = demoWordsByLang?.[lang.trim().toLowerCase()] ?? []

  const appendDemoWords = (words: string[]) => {
    if (words.length === 0) return
    setPasteText((prev) => {
      const existing = new Set(
        prev
          .split(/\r?\n/)
          .map((line) => line.split(/\t|\s{2,}/)[0]?.trim().toLowerCase())
          .filter(Boolean),
      )
      const toAdd = words.filter((w) => !existing.has(w.trim().toLowerCase()))
      if (toAdd.length === 0) return prev
      const trimmed = prev.trimEnd()
      return trimmed ? `${trimmed}\n${toAdd.join('\n')}` : toAdd.join('\n')
    })
  }

  const insertAtSelection = (inserted: string) => {
    const el = textareaRef.current
    if (!el) {
      setPasteText((prev) => prev + inserted)
      return
    }
    const start = el.selectionStart ?? pasteText.length
    const end = el.selectionEnd ?? pasteText.length
    const next = pasteText.slice(0, start) + inserted + pasteText.slice(end)
    setPasteText(next)
    const caret = start + inserted.length
    window.requestAnimationFrame(() => {
      if (textareaRef.current) {
        textareaRef.current.selectionStart = caret
        textareaRef.current.selectionEnd = caret
      }
    })
  }

  const handleTextareaKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Tab' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      insertAtSelection('\t')
    }
  }

  const handleTextareaPaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const plain = e.clipboardData.getData('text/plain')
    if (plain.includes('\t')) {
      return
    }
    const html = e.clipboardData.getData('text/html')
    const tableTsv = extractTsvFromHtmlTable(html)
    if (tableTsv) {
      e.preventDefault()
      insertAtSelection(tableTsv)
    }
  }

  const handlePasteSubmit = async (allowOfflineFallback = false) => {
    if (!pasteText.trim()) return
    setSubmitting(true)
    setError(null)
    try {
      const summary = await api.intakePaste(pasteText, lang, allowOfflineFallback)
      setPasteText('')
      setOfflinePending(null)
      onImported(summary)
      onClose()
    } catch (err) {
      if (!allowOfflineFallback && isAnkiOfflineError(err)) {
        setOfflinePending({ kind: 'paste' })
        void onRefreshAnkiStatus()
      } else {
        setError(err instanceof Error ? err.message : '导入失败')
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handleFileChange = async (file: File | null, allowOfflineFallback = false) => {
    if (!file) return
    setSubmitting(true)
    setError(null)
    try {
      const summary = await api.intakeFile(file, lang, allowOfflineFallback)
      setOfflinePending(null)
      onImported(summary)
      onClose()
    } catch (err) {
      if (!allowOfflineFallback && isAnkiOfflineError(err)) {
        setOfflinePending({ kind: 'file', file })
        void onRefreshAnkiStatus()
      } else {
        setError(err instanceof Error ? err.message : '表格解析失败')
      }
    } finally {
      setSubmitting(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleOfflineRetryOrProceed = async (allowOfflineFallback: boolean) => {
    if (!offlinePending) return
    if (offlinePending.kind === 'paste') {
      await handlePasteSubmit(allowOfflineFallback)
    } else {
      await handleFileChange(offlinePending.file, allowOfflineFallback)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 dark:bg-black/60 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-stone-100 dark:border-stone-800 px-5 py-3.5 gap-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
              生词进料（只读导入）
            </h2>
            <div className="inline-flex rounded-md bg-stone-100 dark:bg-stone-800 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setTab('paste')}
                className={`rounded px-2.5 py-1 font-medium transition cursor-pointer ${
                  tab === 'paste'
                    ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-xs'
                    : 'text-stone-500 dark:text-stone-400'
                }`}
              >
                纯文本粘贴
              </button>
              <button
                type="button"
                onClick={() => setTab('file')}
                className={`rounded px-2.5 py-1 font-medium transition cursor-pointer ${
                  tab === 'file'
                    ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-xs'
                    : 'text-stone-500 dark:text-stone-400'
                }`}
              >
                .xlsx / .csv 文件
              </button>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {!ankiOnline && !offlinePending && (
            <div className="flex items-start justify-between gap-2 rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/50 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
                <span>
                  Anki 当前未启动，建议先开启 Anki 以实时核对删卡状态；继续导入需确认改用本地历史记录强制去重。
                </span>
              </div>
              <button
                type="button"
                onClick={() => void onRefreshAnkiStatus()}
                className="inline-flex shrink-0 items-center gap-1 rounded border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/50 cursor-pointer"
              >
                <RefreshCw className="h-3 w-3" />
                重检
              </button>
            </div>
          )}

          <div className="flex items-center justify-between text-xs text-stone-500 dark:text-stone-400">
            <span>默认语种（表格未填 lang 列时生效）</span>
            <select
              value={lang}
              onChange={(e) => setLang(e.target.value)}
              className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2.5 py-1 text-xs font-medium text-stone-800 dark:text-stone-100 focus:outline-none focus:ring-2 focus:ring-stone-300 dark:focus:ring-stone-700"
            >
              <option value="en">English (en)</option>
              <option value="ja">日本語 (ja)</option>
            </select>
          </div>

          {tab === 'paste' ? (
            <div className="space-y-3">
              <textarea
                ref={textareaRef}
                rows={7}
                autoFocus
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                onKeyDown={handleTextareaKeyDown}
                onPaste={handleTextareaPaste}
                placeholder={
                  '每行一个词头，按 Tab 或输入 2+ 空格分隔语境提示：\nrecord\tnoun: achievement\napple\nserendipity'
                }
                className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-stone-50/50 dark:bg-stone-950 p-3 font-mono text-sm text-stone-800 dark:text-stone-100 [tab-size:4] placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:border-stone-400 dark:focus:border-stone-500 focus:bg-white dark:focus:bg-stone-950 focus:outline-none"
              />
              {activeDemoWords.length > 0 && (
                <div className="rounded-lg border border-sky-200/80 dark:border-sky-900/80 bg-sky-50/60 dark:bg-sky-950/35 px-3 py-2 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-sky-900 dark:text-sky-200">
                    <span className="font-medium">
                      已启用内置示例词典（{activeDemoWords.length} 词，点击追加）
                    </span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => appendDemoWords(activeDemoWords.slice(0, 3))}
                        className="rounded border border-sky-300 dark:border-sky-700 bg-white/90 dark:bg-sky-900/50 px-1.5 py-0.5 text-[10px] font-medium text-sky-800 dark:text-sky-200 hover:bg-sky-100 dark:hover:bg-sky-900 cursor-pointer"
                      >
                        填入 3 词
                      </button>
                      <button
                        type="button"
                        onClick={() => appendDemoWords(activeDemoWords)}
                        className="rounded border border-sky-300 dark:border-sky-700 bg-white/90 dark:bg-sky-900/50 px-1.5 py-0.5 text-[10px] font-medium text-sky-800 dark:text-sky-200 hover:bg-sky-100 dark:hover:bg-sky-900 cursor-pointer"
                      >
                        填入全部
                      </button>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1 max-h-20 overflow-y-auto">
                    {activeDemoWords.map((word) => (
                      <button
                        key={word}
                        type="button"
                        onClick={() => appendDemoWords([word])}
                        className="rounded-full border border-sky-200 dark:border-sky-800 bg-white/90 dark:bg-stone-900/80 px-2 py-0.5 font-mono text-[11px] text-sky-900 dark:text-sky-200 hover:border-sky-400 hover:bg-sky-100/70 dark:hover:bg-sky-900/60 transition cursor-pointer"
                      >
                        + {word}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-md border border-stone-200 dark:border-stone-700 px-3 py-1.5 text-xs font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-50 dark:hover:bg-stone-800 cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={submitting || !pasteText.trim()}
                  onClick={() => void handlePasteSubmit(false)}
                  className="rounded-md bg-stone-900 dark:bg-stone-100 px-3.5 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:bg-stone-300 dark:disabled:bg-stone-700 cursor-pointer"
                >
                  {submitting ? '导入中...' : '导入待审队列'}
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <label className="flex flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-stone-200 dark:border-stone-700 bg-stone-50/60 dark:bg-stone-950/50 px-6 py-10 text-center hover:border-stone-400 dark:hover:border-stone-500 hover:bg-stone-50 dark:hover:bg-stone-900 transition cursor-pointer">
                <FileSpreadsheet className="h-8 w-8 text-stone-400" />
                <div className="text-sm font-medium text-stone-700 dark:text-stone-200">
                  点击选择 <span className="font-mono">.xlsx</span> 或{' '}
                  <span className="font-mono">.csv</span> 词表
                </div>
                <p className="text-xs text-stone-500 dark:text-stone-400">
                  默认 3 列：headword、lang、context_hint；自定义列自动透传，绝不修改原文件
                </p>
                <span className="mt-1 inline-flex items-center gap-1.5 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-3 py-1 text-xs font-medium text-stone-700 dark:text-stone-200">
                  <Upload className="h-3.5 w-3.5" />
                  {submitting ? '解析中...' : '选择文件'}
                </span>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".xlsx,.xlsm,.csv"
                  disabled={submitting}
                  className="hidden"
                  onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
                />
              </label>
            </div>
          )}

          {offlinePending && (
            <div className="rounded-lg border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/50 p-3 space-y-2.5 text-xs text-amber-900 dark:text-amber-200">
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
                <div className="space-y-1">
                  <p className="font-medium">Anki 未启动，无法实时核对卡片是否已删除</p>
                  <p className="text-amber-800 dark:text-amber-300 leading-relaxed">
                    请先打开桌面版 Anki 后点击重试；若您明知风险仍决定离线导入，系统将使用本地历史记录强制拦截曾推送过的重复词（已在 Anki 删除的旧词可能会被误拦）。
                  </p>
                  {offlinePending.kind === 'file' && (
                    <p className="font-mono text-[11px] text-amber-700 dark:text-amber-400">
                      待导入文件：{offlinePending.file.name}
                    </p>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => void handleOfflineRetryOrProceed(false)}
                  className="rounded-md border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-2.5 py-1 text-xs font-medium text-amber-900 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900/40 disabled:opacity-50 cursor-pointer"
                >
                  {submitting ? '检测中...' : '重试（已开启 Anki）'}
                </button>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => void handleOfflineRetryOrProceed(true)}
                  className="rounded-md bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50 cursor-pointer"
                >
                  {submitting ? '导入中...' : '知晓风险，仍要离线导入'}
                </button>
              </div>
            </div>
          )}

          {error && (
            <div className="rounded-md border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/50 px-3 py-2 text-xs text-red-700 dark:text-red-300">
              {error}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
