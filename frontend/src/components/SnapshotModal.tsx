import { useEffect, useState } from 'react'
import { Download, FolderOpen, Loader2, X } from 'lucide-react'

interface SnapshotModalProps {
  open: boolean
  defaultExportDir: string
  busy: boolean
  onClose: () => void
  onConfirmExport: (exportDir: string) => Promise<void>
}

export function SnapshotModal({
  open,
  defaultExportDir,
  busy,
  onClose,
  onConfirmExport,
}: SnapshotModalProps) {
  const [exportDir, setExportDir] = useState(defaultExportDir || './data/snapshots')

  useEffect(() => {
    if (open) {
      setExportDir(defaultExportDir || './data/snapshots')
    }
  }, [defaultExportDir, open])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 dark:bg-black/60 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="导出 Anki 资产快照"
        className="w-full max-w-md rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-stone-100 dark:border-stone-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <FolderOpen className="h-4 w-4 text-stone-500 dark:text-stone-400" />
            <h2 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
              导出 Anki 资产快照 (.xlsx)
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault()
            void onConfirmExport(exportDir.trim())
          }}
          className="p-5 space-y-4"
        >
          <div className="space-y-1.5">
            <label
              htmlFor="ankiloom-snapshot-dir"
              className="block text-xs font-medium text-stone-700 dark:text-stone-300"
            >
              导出存放目录
            </label>
            <input
              id="ankiloom-snapshot-dir"
              type="text"
              autoFocus
              value={exportDir}
              onChange={(e) => setExportDir(e.target.value)}
              placeholder="./data/snapshots"
              className="w-full rounded-lg border border-stone-200 dark:border-stone-700 bg-stone-50/70 dark:bg-stone-950 px-3 py-2 font-mono text-xs text-stone-800 dark:text-stone-100 placeholder:text-stone-400 focus:border-stone-400 dark:focus:border-stone-500 focus:bg-white dark:focus:bg-stone-950 focus:outline-none"
            />
            <p className="text-[11px] text-stone-400 dark:text-stone-500">
              默认读取配置 <span className="font-mono">storage.snapshot_export_dir</span>；可按本次需要改为任意本地目录（留空则使用默认目录）。
            </p>
          </div>

          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onClose}
              className="rounded-md border border-stone-200 dark:border-stone-700 px-3 py-1.5 text-xs font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-50 dark:hover:bg-stone-800 cursor-pointer"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-md bg-stone-900 dark:bg-stone-100 px-3.5 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:opacity-50 cursor-pointer"
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              {busy ? '导出中...' : '确认导出'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
