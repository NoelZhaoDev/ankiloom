import { Download, Loader2, Package, RefreshCw, X } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { api, type ApkgExportBatch } from '../api/client'

interface ApkgHistoryModalProps {
  open: boolean
  onClose: () => void
}

function formatBatchTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function ApkgHistoryModal({ open, onClose }: ApkgHistoryModalProps) {
  const [batches, setBatches] = useState<ApkgExportBatch[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadBatches = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await api.listApkgExports(20)
      setBatches(res.items ?? [])
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载导出历史失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (open) {
      void loadBatches()
    }
  }, [open, loadBatches])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 dark:bg-black/60 backdrop-blur-[1px] p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="APKG 导出历史"
        className="w-full max-w-lg max-h-[82dvh] flex flex-col rounded-2xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-2xl overflow-hidden"
      >
        <div className="shrink-0 flex items-center justify-between border-b border-stone-200 dark:border-stone-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Package className="h-4 w-4 text-stone-600 dark:text-stone-300" />
            <div>
              <h2 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
                APKG 导出历史
              </h2>
              <p className="text-[11px] text-stone-500 dark:text-stone-400">
                已导出批次保留在服务端，移动端下载中断可随时重新下载导入 Anki
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => void loadBatches()}
              disabled={loading}
              title="刷新列表"
              className="rounded-md p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 transition cursor-pointer"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              title="关闭 (Esc)"
              className="rounded-md p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 transition cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-2.5">
          {error && (
            <div className="rounded-lg border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/40 px-3 py-2 text-xs text-red-700 dark:text-red-300">
              {error}
            </div>
          )}

          {loading && batches.length === 0 ? (
            <div className="py-10 flex items-center justify-center gap-2 text-xs text-stone-400">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载导出记录...
            </div>
          ) : batches.length === 0 ? (
            <div className="py-10 text-center text-xs text-stone-400 dark:text-stone-500">
              暂无 APKG 导出记录；确认卡片后点击顶栏「导出 APKG」即可生成。
            </div>
          ) : (
            batches.map((batch) => (
              <div
                key={batch.batch_id}
                className="rounded-xl border border-stone-200 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-950/50 p-3 flex items-center justify-between gap-3"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-semibold text-stone-900 dark:text-stone-100">
                      {batch.card_count} 张卡片
                    </span>
                    <span className="text-[11px] text-stone-500 dark:text-stone-400">
                      · {batch.media_count} 个音频
                    </span>
                    <span className="text-[11px] font-mono text-stone-400 dark:text-stone-500">
                      {formatBatchTime(batch.created_at)}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    {batch.decks.map((d) => (
                      <span
                        key={d}
                        className="rounded bg-stone-200/70 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono text-stone-600 dark:text-stone-300"
                      >
                        {d}
                      </span>
                    ))}
                  </div>
                  {batch.headwords.length > 0 && (
                    <p className="text-[11px] text-stone-500 dark:text-stone-400 truncate">
                      {batch.headwords.slice(0, 6).join(' · ')}
                      {batch.headwords.length > 6 ? ` 等 ${batch.headwords.length} 词` : ''}
                    </p>
                  )}
                </div>

                {batch.file_exists ? (
                  <a
                    href={batch.download_url || api.apkgDownloadUrl(batch.batch_id)}
                    download={batch.filename}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 dark:bg-stone-100 px-3 py-1.5 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white transition shrink-0"
                  >
                    <Download className="h-3.5 w-3.5" />
                    下载
                  </a>
                ) : (
                  <span className="text-[11px] text-stone-400 dark:text-stone-500 shrink-0">
                    文件已清理
                  </span>
                )}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
