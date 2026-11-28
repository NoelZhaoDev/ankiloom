import {
  BookOpen,
  Download,
  Flag,
  History,
  LogOut,
  Moon,
  MoreHorizontal,
  Package,
  PanelLeft,
  Plus,
  Send,
  Settings,
  Sun,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { AnkiStatus, DeliveryChannel, DeliveryMode, ProposalMode } from '../api/client'
import type { ViewportTier } from '../hooks/useViewportTier'

interface TopBarProps {
  mode: ProposalMode
  deliveryMode: DeliveryMode
  deliveryChannel: DeliveryChannel
  canPush: boolean
  canExportApkg: boolean
  authEnabled: boolean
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
  onExportApkg: () => void
  onOpenApkgHistory: () => void
  onExportSnapshot: () => void
  onOpenSettings: () => void
  onLogout: () => void
}

export function TopBar({
  mode,
  deliveryMode,
  deliveryChannel,
  canPush,
  canExportApkg,
  authEnabled,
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
  onExportApkg,
  onOpenApkgHistory,
  onExportSnapshot,
  onOpenSettings,
  onLogout,
}: TopBarProps) {
  const [moreOpen, setMoreOpen] = useState(false)
  const moreRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!moreOpen) return
    const handlePointerDown = (evt: MouseEvent) => {
      if (moreRef.current && !moreRef.current.contains(evt.target as Node)) {
        setMoreOpen(false)
      }
    }
    const handleKey = (evt: KeyboardEvent) => {
      if (evt.key === 'Escape') setMoreOpen(false)
    }
    window.addEventListener('mousedown', handlePointerDown)
    window.addEventListener('keydown', handleKey)
    return () => {
      window.removeEventListener('mousedown', handlePointerDown)
      window.removeEventListener('keydown', handleKey)
    }
  }, [moreOpen])

  const isApkgChannel = deliveryChannel === 'apkg'
  const isApkgOnly = deliveryMode === 'apkg'
  const isHybrid = deliveryMode === 'hybrid'

  const isOnline = ankiStatus?.anki_online ?? ankiStatus?.online ?? false
  const statusColor = isApkgOnly
    ? 'bg-sky-500'
    : ankiStatus === null
      ? 'bg-stone-300 dark:bg-stone-600'
      : isHybrid
        ? isApkgChannel
          ? 'bg-sky-500'
          : 'bg-emerald-500'
        : isOnline
          ? 'bg-emerald-500'
          : 'bg-amber-400'

  const statusText = isApkgOnly
    ? 'APKG 模式'
    : ankiStatus === null
      ? isHybrid
        ? 'Hybrid · 检测中'
        : '检测中'
      : isHybrid
        ? isApkgChannel
          ? 'Hybrid · APKG'
          : 'Hybrid · 直推'
        : isOnline
          ? 'Anki 在线'
          : 'Anki 离线'

  const statusBadgeClass = isHybrid && ankiStatus !== null
    ? isApkgChannel
      ? 'text-sky-700 dark:text-sky-300'
      : 'text-emerald-700 dark:text-emerald-300'
    : 'text-stone-500 dark:text-stone-400'

  const statusTitle =
    ankiStatus?.reason ||
    ankiStatus?.message ||
    (isApkgOnly
      ? 'APKG 离线导出模式（无需桌面 AnkiConnect）'
      : ankiStatus === null
        ? '正在检测 AnkiConnect...'
        : isOnline
          ? `AnkiConnect 已连接 (${ankiStatus.connect_url})`
          : 'AnkiConnect 离线 (E-ANKI-OFF)')

  const showQueueToggle = viewportTier !== 'wide' || !queueDrawerOpen

  const handlePrimaryOutput = () => {
    if (isApkgChannel) {
      onExportApkg()
    } else {
      onPushAnki()
    }
  }

  return (
    <header className="h-12 shrink-0 border-b border-stone-200 dark:border-stone-800 bg-white/95 dark:bg-stone-900/95 px-2.5 sm:px-4 backdrop-blur flex items-center justify-between gap-2 min-w-0 z-20">
      {/* Left: Queue toggle, brand, reloom tag (when active), progress, mode/status indicator */}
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

        {mode === 'reloom' && (
          <span className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium shrink-0 bg-amber-100 text-amber-800 border border-amber-200 dark:bg-amber-950/70 dark:text-amber-300 dark:border-amber-800">
            旧卡返工
          </span>
        )}

        <span className="text-xs font-mono text-stone-500 dark:text-stone-400 tabular-nums shrink-0">
          {queueTotal > 0 && currentIndex >= 0 ? `${currentIndex + 1}/${queueTotal}` : `0/${queueTotal}`}
        </span>

        <span
          title={statusTitle}
          className={`inline-flex items-center gap-1.5 text-xs cursor-default shrink-0 ${statusBadgeClass}`}
        >
          <span className={`h-2 w-2 rounded-full ${statusColor}`} />
          <span className="hidden md:inline font-medium">{statusText}</span>
        </span>
      </div>

      {/* Right: Decluttered Primary Actions (+ Import, Primary Output, More Menu, Reference, Settings) */}
      <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
        <button
          type="button"
          onClick={onOpenIntake}
          title="导入/粘贴生词"
          className="inline-flex items-center gap-1 rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 sm:px-2.5 py-1 text-xs font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-700 transition cursor-pointer"
        >
          <Plus className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">导入</span>
        </button>

        <button
          type="button"
          disabled={busyAction !== null || approvedCount === 0}
          onClick={handlePrimaryOutput}
          title={isApkgChannel ? '打包并下载 .apkg 文件导入手机或桌面 Anki' : '推送已确认卡片至 Anki'}
          className="inline-flex items-center gap-1 rounded-md bg-stone-900 dark:bg-stone-100 px-2 sm:px-2.5 py-1 text-xs font-medium text-white dark:text-stone-900 hover:bg-stone-800 dark:hover:bg-white disabled:bg-stone-300 dark:disabled:bg-stone-700 dark:disabled:text-stone-500 transition cursor-pointer"
        >
          {isApkgChannel ? (
            <Package className="h-3.5 w-3.5" />
          ) : (
            <Send className="h-3.5 w-3.5" />
          )}
          <span className="hidden sm:inline">
            {isApkgChannel
              ? busyAction === 'apkg'
                ? '打包中...'
                : '导出 APKG'
              : busyAction === 'push'
                ? '推送中...'
                : '推送至 Anki'}
          </span>
          {approvedCount > 0 && (
            <span className="rounded-full bg-white/20 dark:bg-stone-900/15 px-1.5 py-0.2 text-[10px] font-mono tabular-nums">
              {approvedCount}
            </span>
          )}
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
            <span className="hidden sm:inline">参考</span>
          </button>
        )}

        {/* Secondary Actions Overflow Menu */}
        <div ref={moreRef} className="relative">
          <button
            type="button"
            onClick={() => setMoreOpen((v) => !v)}
            title="更多操作"
            aria-label="更多操作"
            aria-expanded={moreOpen}
            className={`inline-flex items-center justify-center rounded-md border p-1.5 transition cursor-pointer ${
              moreOpen
                ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 hover:text-stone-900 dark:hover:text-white'
            }`}
          >
            <MoreHorizontal className="h-3.5 w-3.5" />
          </button>

          {moreOpen && (
            <div className="absolute right-0 mt-1.5 w-48 rounded-xl border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 shadow-xl py-1.5 z-50 text-xs">
              {canExportApkg && deliveryChannel === 'ankiconnect' && (
                <button
                  type="button"
                  disabled={busyAction !== null || approvedCount === 0}
                  onClick={() => {
                    setMoreOpen(false)
                    onExportApkg()
                  }}
                  className="w-full px-3 py-2 text-left flex items-center justify-between gap-2 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 disabled:opacity-40 cursor-pointer"
                >
                  <span className="inline-flex items-center gap-2">
                    <Package className="h-3.5 w-3.5 text-stone-500" />
                    导出 APKG
                  </span>
                  {approvedCount > 0 && (
                    <span className="font-mono text-[10px] text-stone-400">{approvedCount}</span>
                  )}
                </button>
              )}

              {canExportApkg && (
                <button
                  type="button"
                  onClick={() => {
                    setMoreOpen(false)
                    onOpenApkgHistory()
                  }}
                  className="w-full px-3 py-2 text-left flex items-center gap-2 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 cursor-pointer"
                >
                  <History className="h-3.5 w-3.5 text-stone-500" />
                  APKG 导出历史
                </button>
              )}

              {canPush && (
                <>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => {
                      setMoreOpen(false)
                      onPullFlagged()
                    }}
                    className="w-full px-3 py-2 text-left flex items-center gap-2 text-stone-700 dark:text-stone-200 hover:bg-amber-50 dark:hover:bg-amber-950/50 hover:text-amber-800 dark:hover:text-amber-300 disabled:opacity-40 cursor-pointer"
                  >
                    <Flag className="h-3.5 w-3.5 text-amber-500" />
                    {busyAction === 'pull' ? '正在拉取返工...' : '拉取返工旗标'}
                  </button>

                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => {
                      setMoreOpen(false)
                      onExportSnapshot()
                    }}
                    className="w-full px-3 py-2 text-left flex items-center gap-2 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 disabled:opacity-40 cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5 text-stone-500" />
                    {busyAction === 'snapshot' ? '导出快照中...' : '导出 Anki 快照'}
                  </button>
                </>
              )}

              <div className="my-1 border-t border-stone-100 dark:border-stone-800" />

              <button
                type="button"
                onClick={() => {
                  setMoreOpen(false)
                  onToggleTheme()
                }}
                className="w-full px-3 py-2 text-left flex items-center gap-2 text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 cursor-pointer"
              >
                {isDark ? (
                  <Sun className="h-3.5 w-3.5 text-amber-400" />
                ) : (
                  <Moon className="h-3.5 w-3.5 text-stone-500" />
                )}
                {isDark ? '切换为浅色主题' : '切换为深色主题'}
              </button>

              {authEnabled && (
                <button
                  type="button"
                  onClick={() => {
                    setMoreOpen(false)
                    onLogout()
                  }}
                  className="w-full px-3 py-2 text-left flex items-center gap-2 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/40 cursor-pointer"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  退出锁定
                </button>
              )}
            </div>
          )}
        </div>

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
