import { useRef, useState, type ClipboardEvent, type KeyboardEvent } from 'react'
import { FileSpreadsheet, Upload, X } from 'lucide-react'
import { api, type IntakeSummary } from '../api/client'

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
  onClose: () => void
  onImported: (summary: IntakeSummary) => void
}

export function IntakeModal({
  open,
  defaultLang,
  onClose,
  onImported,
}: IntakeModalProps) {
  const [tab, setTab] = useState<'paste' | 'file'>('paste')
  const [lang, setLang] = useState(defaultLang || 'en')
  const [pasteText, setPasteText] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  if (!open) return null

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

  const handlePasteSubmit = async () => {
    if (!pasteText.trim()) return
    setSubmitting(true)
    setError(null)
    try {
      const summary = await api.intakePaste(pasteText, lang)
      setPasteText('')
      onImported(summary)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '导入失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleFileChange = async (file: File | null) => {
    if (!file) return
    setSubmitting(true)
    setError(null)
    try {
      const summary = await api.intakeFile(file, lang)
      onImported(summary)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : '表格解析失败')
    } finally {
      setSubmitting(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/35 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-xl border border-stone-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-stone-100 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <h2 className="text-sm font-semibold text-stone-900">生词进料（只读导入）</h2>
            <div className="inline-flex rounded-md bg-stone-100 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setTab('paste')}
                className={`rounded px-2.5 py-1 font-medium transition cursor-pointer ${
                  tab === 'paste' ? 'bg-white text-stone-900 shadow-xs' : 'text-stone-500'
                }`}
              >
                纯文本粘贴
              </button>
              <button
                type="button"
                onClick={() => setTab('file')}
                className={`rounded px-2.5 py-1 font-medium transition cursor-pointer ${
                  tab === 'file' ? 'bg-white text-stone-900 shadow-xs' : 'text-stone-500'
                }`}
              >
                .xlsx / .csv 文件
              </button>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          <div className="flex items-center justify-between text-xs text-stone-500">
            <span>默认语种（表格未填 lang 列时生效）</span>
            <select
              value={lang}
              onChange={(e) => setLang(e.target.value)}
              className="rounded-md border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-800 focus:outline-none focus:ring-2 focus:ring-stone-300"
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
                className="w-full rounded-lg border border-stone-200 bg-stone-50/50 p-3 font-mono text-sm text-stone-800 [tab-size:4] placeholder:text-stone-400 focus:border-stone-400 focus:bg-white focus:outline-none"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-md border border-stone-200 px-3 py-1.5 text-xs font-medium text-stone-600 hover:bg-stone-50 cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={submitting || !pasteText.trim()}
                  onClick={handlePasteSubmit}
                  className="rounded-md bg-stone-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-stone-800 disabled:bg-stone-300 cursor-pointer"
                >
                  {submitting ? '导入中...' : '导入待审队列'}
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <label className="flex flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-stone-200 bg-stone-50/60 px-6 py-10 text-center hover:border-stone-400 hover:bg-stone-50 transition cursor-pointer">
                <FileSpreadsheet className="h-8 w-8 text-stone-400" />
                <div className="text-sm font-medium text-stone-700">
                  点击选择 <span className="font-mono">.xlsx</span> 或{' '}
                  <span className="font-mono">.csv</span> 词表
                </div>
                <p className="text-xs text-stone-500">
                  默认 3 列：headword、lang、context_hint；自定义列自动透传，绝不修改原文件
                </p>
                <span className="mt-1 inline-flex items-center gap-1.5 rounded-md border border-stone-200 bg-white px-3 py-1 text-xs font-medium text-stone-700">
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

          {error && (
            <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {error}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
