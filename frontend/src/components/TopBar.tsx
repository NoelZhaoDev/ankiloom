import { Download, Flag, Plus, Send, Settings } from 'lucide-react'
import type { AnkiStatus, ProposalMode } from '../api/client'

interface TopBarProps {
  mode: ProposalMode
  currentIndex: number
  queueTotal: number
  approvedCount: number
  ankiStatus: AnkiStatus | null
  busyAction: string | null
  onOpenIntake: () => void
  onPullFlagged: () => void
  onPushAnki: () => void
  onExportSnapshot: () => void
  onOpenSettings: () => void
}

export function TopBar({
  mode,
  currentIndex,
  queueTotal,
  approvedCount,
  ankiStatus,
  busyAction,
  onOpenIntake,
  onPullFlagged,
  onPushAnki,
  onExportSnapshot,
  onOpenSettings,
}: TopBarProps) {
  const isOnline = ankiStatus?.online ?? false
  const statusColor =
    ankiStatus === null
      ? 'bg-stone-300'
      : isOnline
        ? 'bg-emerald-500'
        : 'bg-amber-400'
  const statusTitle =
    ankiStatus === null
      ? '正在检测 AnkiConnect...'
      : isOnline
        ? `AnkiConnect 已连接 (${ankiStatus.connect_url})`
        : ankiStatus.message || 'AnkiConnect 离线 (E-ANKI-OFF)'

  return (
    <header className="h-12 shrink-0 border-b border-stone-200 bg-white/90 px-4 backdrop-blur flex items-center justify-between gap-3">
      {/* Left: Mode tag, queue progress, AnkiConnect status light */}
      <div className="flex items-center gap-3 min-w-0">
        <span className="text-sm font-semibold tracking-tight text-stone-900 select-none">
          AnkiLoom
        </span>

        <span
          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
            mode === 'reloom'
              ? 'bg-amber-100 text-amber-800 border border-amber-200'
              : 'bg-stone-100 text-stone-700 border border-stone-200'
          }`}
        >
          {mode === 'reloom' ? '旧卡返工' : '新词入库'}
        </span>

        <span className="text-xs font-mono text-stone-500 tabular-nums">
          {queueTotal > 0 ? `${currentIndex + 1} / ${queueTotal}` : '0 / 0'}
        </span>

        <span
          title={statusTitle}
          className="inline-flex items-center gap-1.5 text-xs text-stone-500 cursor-default"
        >
          <span className={`h-2 w-2 rounded-full ${statusColor}`} />
          <span className="hidden sm:inline">
            {ankiStatus === null ? '检测中' : isOnline ? 'Anki 在线' : 'Anki 离线'}
          </span>
        </span>
      </div>

      {/* Right: 4 lightweight trigger buttons */}
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onOpenIntake}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 transition cursor-pointer"
        >
          <Plus className="h-3.5 w-3.5" />
          导入/粘贴
        </button>

        <button
          type="button"
          disabled={busyAction !== null}
          onClick={onPullFlagged}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-amber-50 hover:border-amber-200 hover:text-amber-800 disabled:opacity-50 transition cursor-pointer"
        >
          <Flag className="h-3.5 w-3.5" />
          {busyAction === 'pull' ? '拉取中...' : '拉取返工旗标'}
        </button>

        <button
          type="button"
          disabled={busyAction !== null || approvedCount === 0}
          onClick={onPushAnki}
          className="inline-flex items-center gap-1.5 rounded-md bg-stone-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-stone-800 disabled:bg-stone-300 transition cursor-pointer"
        >
          <Send className="h-3.5 w-3.5" />
          {busyAction === 'push' ? '推送中...' : '推送至 Anki'}
          {approvedCount > 0 && (
            <span className="ml-0.5 rounded-full bg-white/20 px-1.5 py-0.2 text-[11px] font-mono tabular-nums">
              {approvedCount}
            </span>
          )}
        </button>

        <button
          type="button"
          disabled={busyAction !== null}
          onClick={onExportSnapshot}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50 transition cursor-pointer"
        >
          <Download className="h-3.5 w-3.5" />
          {busyAction === 'snapshot' ? '导出中...' : '导出快照'}
        </button>

        <button
          type="button"
          onClick={onOpenSettings}
          title="配置与连通性自检"
          aria-label="打开配置抽屉"
          className="inline-flex items-center justify-center rounded-md border border-stone-200 bg-white p-1.5 text-stone-600 hover:bg-stone-100 hover:text-stone-900 transition cursor-pointer"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>
    </header>
  )
}
