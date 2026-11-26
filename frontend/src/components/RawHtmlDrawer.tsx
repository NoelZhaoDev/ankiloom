import { BookOpen, X } from 'lucide-react'
import type { RawHtmlEntry } from '../api/client'

interface RawHtmlDrawerProps {
  open: boolean
  loading: boolean
  entries: RawHtmlEntry[]
  onClose: () => void
}

function wrapRawHtml(html: string): string {
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 13px;
    line-height: 1.55;
    color: #292524;
    padding: 12px 14px;
    margin: 0;
    background: #fafaf9;
    word-break: break-word;
  }
  img { max-width: 100%; height: auto; }
  a { color: #0369a1; text-decoration: none; }
</style>
</head>
<body>${html}</body>
</html>`
}

export function RawHtmlDrawer({
  open,
  loading,
  entries,
  onClose,
}: RawHtmlDrawerProps) {
  if (!open) return null

  return (
    <aside className="w-[440px] max-w-[45vw] shrink-0 border-l border-stone-200 bg-white flex flex-col h-full">
      <div className="h-11 shrink-0 border-b border-stone-100 px-4 flex items-center justify-between">
        <div className="flex items-center gap-2 text-xs font-semibold text-stone-700">
          <BookOpen className="h-3.5 w-3.5 text-stone-500" />
          原词典 HTML 逃生舱
          <span className="kbd-cap ml-1">R</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-3 bg-stone-50/70">
        {loading ? (
          <div className="py-12 text-center text-xs text-stone-400">正在加载原始词典条目...</div>
        ) : entries.length === 0 ? (
          <div className="py-12 text-center text-xs text-stone-400">
            当前词头无本地原词典 HTML 记录
          </div>
        ) : (
          entries.map((entry) => (
            <div
              key={`${entry.dict_id}:${entry.entry_key}`}
              className="rounded-lg border border-stone-200 bg-white overflow-hidden flex flex-col"
            >
              <div className="border-b border-stone-100 bg-stone-50 px-3 py-1.5 text-[11px] font-mono text-stone-500 flex items-center justify-between">
                <span>{entry.dict_id}</span>
                <span>{entry.entry_key}</span>
              </div>
              <iframe
                title={`raw-${entry.dict_id}-${entry.entry_key}`}
                sandbox=""
                srcDoc={wrapRawHtml(entry.html)}
                className="w-full h-[380px] border-0 bg-stone-50"
              />
            </div>
          ))
        )}
      </div>
    </aside>
  )
}
