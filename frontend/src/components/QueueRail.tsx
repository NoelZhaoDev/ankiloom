import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Eye,
  EyeOff,
  Flag,
  ListChecks,
  PanelLeftClose,
  Trash2,
  X,
} from 'lucide-react'
import type { CardProposal, ProposalStatus } from '../api/client'

interface QueueRailProps {
  items: CardProposal[]
  activeProposalId: string | null
  variant: 'docked' | 'drawer'
  open: boolean
  onSelect: (proposalId: string) => void
  onDeleteItem: (proposalId: string) => void
  onClearSkipped: () => void
  onClose: () => void
}

function statusMeta(status: ProposalStatus): {
  label: string
  dotClass: string
  textClass: string
} {
  switch (status) {
    case 'PENDING':
      return {
        label: '预热中',
        dotClass: 'bg-amber-400 animate-pulse',
        textClass: 'text-amber-700 dark:text-amber-300',
      }
    case 'ENRICHED':
      return {
        label: '待审',
        dotClass: 'bg-sky-500 dark:bg-sky-400',
        textClass: 'text-sky-700 dark:text-sky-300',
      }
    case 'APPROVED':
      return {
        label: '已过',
        dotClass: 'bg-emerald-500 dark:bg-emerald-400',
        textClass: 'text-emerald-700 dark:text-emerald-300',
      }
    case 'SKIPPED':
      return {
        label: '跳过',
        dotClass: 'bg-stone-400 dark:bg-stone-500',
        textClass: 'text-stone-500 dark:text-stone-400',
      }
    case 'ERROR':
      return {
        label: '异常',
        dotClass: 'bg-red-500',
        textClass: 'text-red-600 dark:text-red-400',
      }
    default:
      return {
        label: status,
        dotClass: 'bg-stone-300',
        textClass: 'text-stone-500',
      }
  }
}

export function QueueRail({
  items,
  activeProposalId,
  variant,
  open,
  onSelect,
  onDeleteItem,
  onClearSkipped,
  onClose,
}: QueueRailProps) {
  const [hideSkipped, setHideSkipped] = useState(false)
  const activeItemRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    activeItemRef.current?.scrollIntoView({ block: 'nearest' })
  }, [activeProposalId, open])

  const stats = useMemo(() => {
    let pending = 0
    let enriched = 0
    let approved = 0
    let skipped = 0
    let errored = 0
    for (const item of items) {
      if (item.status === 'PENDING') pending += 1
      else if (item.status === 'ENRICHED') enriched += 1
      else if (item.status === 'APPROVED') approved += 1
      else if (item.status === 'SKIPPED') skipped += 1
      else if (item.status === 'ERROR') errored += 1
    }
    return { pending, enriched, approved, skipped, errored, total: items.length }
  }, [items])

  const visibleItems = useMemo(
    () => (hideSkipped ? items.filter((item) => item.status !== 'SKIPPED') : items),
    [hideSkipped, items],
  )

  const duplicateOrdinals = useMemo(() => {
    const groups = new Map<string, string[]>()
    for (const item of items) {
      const key = `${item.lang.trim().toLowerCase()}::${item.selected_fields.headword
        .trim()
        .toLowerCase()}`
      const arr = groups.get(key)
      if (arr) arr.push(item.proposal_id)
      else groups.set(key, [item.proposal_id])
    }
    const map = new Map<string, { index: number; total: number }>()
    for (const ids of groups.values()) {
      if (ids.length > 1) {
        ids.forEach((pid, idx) => map.set(pid, { index: idx + 1, total: ids.length }))
      }
    }
    return map
  }, [items])

  if (!open) {
    return null
  }

  const approvedPct = stats.total > 0 ? (stats.approved / stats.total) * 100 : 0
  const skippedPct = stats.total > 0 ? (stats.skipped / stats.total) * 100 : 0

  const panelContent = (
    <aside
      aria-label="当前批次队列轨道"
      className={
        variant === 'docked'
          ? 'w-[20%] min-w-[232px] max-w-[300px] shrink-0 h-full border-r border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 flex flex-col min-h-0'
          : 'relative z-30 w-[296px] max-w-[86vw] h-full border-r border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-2xl flex flex-col min-h-0'
      }
    >
      {/* Header + Collapse + Progress Summary */}
      <div className="shrink-0 border-b border-stone-200 dark:border-stone-800 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 min-w-0">
            <ListChecks className="h-3.5 w-3.5 text-stone-500 dark:text-stone-400 shrink-0" />
            <h2 className="text-xs font-semibold text-stone-800 dark:text-stone-100 truncate">
              队列轨道
            </h2>
            <span className="rounded-full bg-stone-100 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono text-stone-600 dark:text-stone-300 tabular-nums">
              {stats.total}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            title="收起队列轨道 (Q)"
            aria-label="收起队列轨道"
            className="rounded p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 transition cursor-pointer shrink-0"
          >
            {variant === 'docked' ? (
              <PanelLeftClose className="h-3.5 w-3.5" />
            ) : (
              <X className="h-3.5 w-3.5" />
            )}
          </button>
        </div>

        {/* Multi-segment progress bar */}
        <div className="h-1.5 w-full rounded-full bg-stone-100 dark:bg-stone-800 overflow-hidden flex">
          <div
            className="h-full bg-emerald-500 transition-all duration-300"
            style={{ width: `${approvedPct}%` }}
          />
          <div
            className="h-full bg-stone-400/70 dark:bg-stone-500 transition-all duration-300"
            style={{ width: `${skippedPct}%` }}
          />
        </div>

        {/* Status dot counts */}
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10px] text-stone-500 dark:text-stone-400 tabular-nums">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
            预热 {stats.pending}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-sky-500 dark:bg-sky-400" />
            待审 {stats.enriched}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 dark:bg-emerald-400" />
            已过 {stats.approved}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-stone-400 dark:bg-stone-500" />
            跳过 {stats.skipped}
          </span>
          {stats.errored > 0 && (
            <span className="inline-flex items-center gap-1 text-red-600 dark:text-red-400">
              <span className="h-1.5 w-1.5 rounded-full bg-red-500" />
              异常 {stats.errored}
            </span>
          )}
        </div>

        {/* Queue Management Actions (Filter & Archive/Clear Skipped) */}
        {stats.skipped > 0 && (
          <div className="flex items-center justify-between gap-1.5 pt-0.5 text-[10px]">
            <button
              type="button"
              onClick={() => setHideSkipped((v) => !v)}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-stone-500 dark:text-stone-400 hover:bg-stone-100 dark:hover:bg-stone-800 hover:text-stone-800 dark:hover:text-stone-200 transition cursor-pointer"
            >
              {hideSkipped ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
              {hideSkipped ? `显示跳过 (${stats.skipped})` : '隐藏已跳过'}
            </button>
            <button
              type="button"
              onClick={onClearSkipped}
              title="从本地队列永久清除全部已跳过词条（不影响 Anki）"
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/60 transition cursor-pointer"
            >
              <Trash2 className="h-3 w-3" />
              清理跳过
            </button>
          </div>
        )}
      </div>

      {/* Scrollable Queue List */}
      <div className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1">
        {visibleItems.length === 0 ? (
          <div className="py-10 px-3 text-center text-xs text-stone-400 dark:text-stone-500">
            {items.length > 0 ? '已隐藏全部跳过词条' : '当前批次暂无词条'}
          </div>
        ) : (
          visibleItems.map((item) => {
            const origIdx = items.findIndex((x) => x.proposal_id === item.proposal_id)
            const isActive = item.proposal_id === activeProposalId
            const meta = statusMeta(item.status)
            const isDoneState = item.status === 'APPROVED' || item.status === 'SKIPPED'
            const dupOrd = duplicateOrdinals.get(item.proposal_id)

            return (
              <div
                key={item.proposal_id}
                ref={isActive ? activeItemRef : null}
                className={`group rounded-lg transition flex items-start border ${
                  isActive
                    ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-200 dark:bg-stone-100 dark:text-stone-950 shadow-2xs'
                    : isDoneState
                      ? 'border-transparent bg-stone-50/70 hover:bg-stone-100 text-stone-600 dark:bg-stone-800/40 dark:hover:bg-stone-800 dark:text-stone-300'
                      : 'border-transparent hover:bg-stone-100/90 text-stone-800 dark:hover:bg-stone-800/80 dark:text-stone-100'
                }`}
              >
                <button
                  type="button"
                  onClick={() => {
                    onSelect(item.proposal_id)
                    if (variant === 'drawer') {
                      onClose()
                    }
                  }}
                  className="flex-1 min-w-0 text-left px-2.5 py-2 flex items-start gap-2 cursor-pointer"
                >
                  <span
                    title={meta.label}
                    className={`mt-1.5 h-2 w-2 rounded-full shrink-0 ${meta.dotClass}`}
                  />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between gap-1.5">
                      <span
                        className={`text-xs font-semibold truncate ${
                          item.status === 'SKIPPED' && !isActive ? 'line-through opacity-75' : ''
                        }`}
                      >
                        {item.selected_fields.headword}
                      </span>
                      <div className="flex items-center gap-1 shrink-0">
                        {dupOrd && (
                          <span
                            title="同词头多卡序号"
                            className={`rounded px-1 py-0.2 text-[9px] font-mono font-medium ${
                              isActive
                                ? 'bg-white/20 text-white dark:bg-stone-900/15 dark:text-stone-900'
                                : 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950/70 dark:text-indigo-300'
                            }`}
                          >
                            {dupOrd.index}/{dupOrd.total}
                          </span>
                        )}
                        {item.mode === 'reloom' && (
                          <Flag
                            className={`h-2.5 w-2.5 ${
                              isActive ? 'text-amber-300 dark:text-amber-600' : 'text-amber-500'
                            }`}
                          />
                        )}
                        <span
                          className={`text-[10px] font-mono tabular-nums ${
                            isActive
                              ? 'text-stone-300 dark:text-stone-600'
                              : 'text-stone-400 dark:text-stone-500'
                          }`}
                        >
                          #{origIdx + 1}
                        </span>
                      </div>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between gap-1.5">
                      <span
                        className={`text-[10px] truncate ${
                          isActive
                            ? 'text-stone-300 dark:text-stone-600'
                            : 'text-stone-400 dark:text-stone-500'
                        }`}
                      >
                        {item.context_hint ||
                          (dupOrd && item.selected_fields.definition
                            ? item.selected_fields.definition
                            : null) ||
                          item.selected_fields.ipa ||
                          item.lang.toUpperCase()}
                      </span>
                      <span
                        className={`text-[10px] shrink-0 font-medium ${
                          isActive ? 'text-stone-200 dark:text-stone-700' : meta.textClass
                        }`}
                      >
                        {meta.label}
                      </span>
                    </div>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => onDeleteItem(item.proposal_id)}
                  title={`从队列删除「${item.selected_fields.headword}」`}
                  aria-label={`删除 ${item.selected_fields.headword}`}
                  className={`mt-1.5 mr-1.5 rounded p-1 opacity-0 group-hover:opacity-100 focus:opacity-100 transition cursor-pointer shrink-0 ${
                    isActive
                      ? 'text-stone-300 hover:bg-white/15 hover:text-white dark:text-stone-500 dark:hover:bg-stone-900/15 dark:hover:text-stone-950'
                      : 'text-stone-400 hover:bg-rose-100 hover:text-rose-600 dark:hover:bg-rose-950/70 dark:hover:text-rose-300'
                  }`}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )
          })
        )}
      </div>

      {/* Footer Keyboard Hint */}
      <div className="shrink-0 border-t border-stone-200 dark:border-stone-800 px-3 py-2 text-[10px] text-stone-400 dark:text-stone-500 flex items-center justify-between">
        <span>
          <span className="kbd-cap mr-1">↑</span>
          <span className="kbd-cap mr-1">↓</span>
          秒回切词
        </span>
        <span>
          <span className="kbd-cap mr-1">Q</span>
          折叠
        </span>
      </div>
    </aside>
  )

  if (variant === 'drawer') {
    return (
      <div className="fixed inset-0 z-30 flex justify-start">
        <div
          className="fixed inset-0 bg-stone-950/35 backdrop-blur-[1px]"
          onClick={onClose}
          aria-hidden="true"
        />
        {panelContent}
      </div>
    )
  }

  return panelContent
}
