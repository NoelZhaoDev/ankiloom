import {
  BookOpen,
  Download,
  Flag,
  Moon,
  PanelLeft,
  Plus,
  Send,
  Settings,
  Sun,
} from 'lucide-react'
import type { AnkiStatus, ProposalMode } from '../api/client'
import type { ViewportTier } from '../hooks/useViewportTier'

interface TopBarProps {
  mode: ProposalMode
  currentIndex: number
  queueTotal: number
  reviewableCount: number
  approvedCount: number
  ankiStatus: AnkiStatus | null
  busyAction: string | null
  viewportTier: ViewportTier
  queueDrawerOpen: boolean
  rightPaneOpen: boolean
  isDark: boolean
  onToggleQueueDrawer: () => void
  onToggleRightPane: () => void
  onToggleTheme: () => void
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
  reviewableCount,
  approvedCount,
  ankiStatus,
  busyAction,
  viewportTier,
  queueDrawerOpen,
  rightPaneOpen,
  isDark,
  onToggleQueueDrawer,
  onToggleRightPane,
  onToggleTheme,
  onOpenIntake,
  onPullFlagged,
  onPushAnki,
  onExportSnapshot,
  onOpenSettings,
}: TopBarProps) {
  const isOnline = ankiStatus?.online ?? false
  const statusColor =
    ankiStatus === null
      ? 'bg-stone-300 dark:bg-stone-600'
      : isOnline
        ? 'bg-emerald-500'
        : 'bg-amber-400'
  const statusTitle =
    ankiStatus === null
      ? '正在检测 AnkiConnect...'
      : isOnline
        ? `AnkiConnect 已连接 (${ankiStatus.connect_url})`
        : ankiStatus.message || 'AnkiConnect 离线 (E-ANKI-OFF)'

  const showQueueToggle = viewportTier !== 'wide' || !queueDrawerOpen

  return (
    <header className="h-12 shrink-0 border-b border-stone-200 dark:border-stone-800 bg-white/95 dark:bg-stone-900/95 px-2.5 sm:px-4 backdrop-blur flex items-center justify-between gap-2 min-w-0">
      {/* Left: Responsive queue toggle, brand, mode tag, progress, AnkiConnect status */}
      <div className="flex items-center gap-1.5 sm:gap-2.5 min-w-0">
        {showQueueToggle && (
          <button
            type="button"
            onClick={onToggleQueueDrawer}
            title="打开 / 收起队列轨道 (Q)"
            aria-label="切换队列轨道"
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition cursor-pointer shrink-0 ${
              queueDrawerOpen
                ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700'
            }`}
          >
            <PanelLeft className="h-3.5 w-3.5" />
            <span className="hidden md:inline">队列</span>
            {reviewableCount > 0 && (
              <span className="rounded-full bg-sky-500/15 text-sky-700 dark:text-sky-300 px-1 text-[10px] font-mono tabular-nums">
                {reviewableCount}
              </span>
            )}
            <span className="hidden lg:inline-flex kbd-cap">Q</span>
          </button>
        )}

        <span className="text-sm font-semibold tracking-tight text-stone-900 dark:text-stone-100 select-none shrink-0">
          AnkiLoom
        </span>

        <span
          className={`hidden sm:inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium shrink-0 ${
            mode === 'reloom'
              ? 'bg-amber-100 text-amber-800 border border-amber-200 dark:bg-amber-950/70 dark:text-amber-300 dark:border-amber-800'
              : 'bg-stone-100 text-stone-700 border border-stone-200 dark:bg-stone-800 dark:text-stone-300 dark:border-stone-700'
          }`}
        >
          {mode === 'reloom' ? '旧卡返工' : '新词入库'}
        </span>

        <span className="text-xs font-mono text-stone-500 dark:text-stone-400 tabular-nums shrink-0">
          {queueTotal > 0 && currentIndex >= 0 ? `${currentIndex + 1}/${queueTotal}` : `0/${queueTotal}`}
        </span>

        <span
          title={statusTitle}
          className="inline-flex items-center gap-1.5 text-xs text-stone-500 dark:text-stone-400 cursor-default shrink-0"
        >
          <span className={`h-2 w-2 rounded-full ${statusColor}`} />
          <span className="hidden md:inline">
            {ankiStatus === null ? '检测中' : isOnline ? 'Anki 在线' : 'Anki 离线'}
          </span>
        </span>
      </div>

      {/* Right: Business triggers, reference toggle, theme toggle, settings gear */}
      <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
        <button
          type="button"
          onClick={onOpenIntake}
          title="导入/粘贴生词"
          className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 sm:px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 transition cursor-pointer"
        >
          <Plus className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">导入/粘贴</span>
        </button>

        <button
          type="button"
          disabled={busyAction !== null}
          onClick={onPullFlagged}
          title="拉取 Anki 返工旗标旧卡"
          className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 sm:px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-amber-50 hover:border-amber-200 hover:text-amber-800 dark:hover:bg-amber-950/60 dark:hover:border-amber-800 dark:hover:text-amber-300 disabled:opacity-50 transition cursor-pointer"
        >
          <Flag className="h-3.5 w-3.5" />
          <span className="hidden lg:inline">
            {busyAction === 'pull' ? '拉取中...' : '拉取返工旗标'}
          </span>
        </button>

        <button
          type="button"
          disabled={busyAction !== null || approvedCount === 0}
          onClick={onPushAnki}
          title="推送已确认卡片至 Anki"
          className="inline-flex items-center gap-1 rounded-md bg-stone-900 dark:bg-stone-100 px-2 sm:px-2.5 py-1 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:bg-stone-300 dark:disabled:bg-stone-700 dark:disabled:text-stone-500 transition cursor-pointer"
        >
          <Send className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">
            {busyAction === 'push' ? '推送中...' : '推送至 Anki'}
          </span>
          {approvedCount > 0 && (
            <span className="rounded-full bg-white/20 dark:bg-stone-900/15 px-1.5 py-0.2 text-[10px] font-mono tabular-nums">
              {approvedCount}
            </span>
          )}
        </button>

        <button
          type="button"
          disabled={busyAction !== null}
          onClick={onExportSnapshot}
          title="导出 Anki 资产快照 (.xlsx)"
          className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 sm:px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 disabled:opacity-50 transition cursor-pointer"
        >
          <Download className="h-3.5 w-3.5" />
          <span className="hidden xl:inline">
            {busyAction === 'snapshot' ? '导出中...' : '导出快照'}
          </span>
        </button>

        {(viewportTier === 'narrow' || !rightPaneOpen) && (
          <button
            type="button"
            onClick={onToggleRightPane}
            title="打开 / 收起原词典与 Anki 实景预览 (R)"
            aria-label="切换右侧参考与预览栏"
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition cursor-pointer ${
              rightPaneOpen
                ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700'
            }`}
          >
            <BookOpen className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">参考/预览</span>
          </button>
        )}

        <button
          type="button"
          onClick={onToggleTheme}
          title={isDark ? '切换为浅色主题' : '切换为深色主题'}
          aria-label={isDark ? '切换为浅色主题' : '切换为深色主题'}
          className="inline-flex items-center justify-center rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 p-1.5 text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 hover:text-stone-900 dark:hover:text-white transition cursor-pointer"
        >
          {isDark ? <Sun className="h-3.5 w-3.5 text-amber-400" /> : <Moon className="h-3.5 w-3.5" />}
        </button>

        <button
          type="button"
          onClick={onOpenSettings}
          title="配置与连通性自检"
          aria-label="打开配置抽屉"
          className="inline-flex items-center justify-center rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 p-1.5 text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 hover:text-stone-900 dark:hover:text-white transition cursor-pointer"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>
    </header>
  )
}
