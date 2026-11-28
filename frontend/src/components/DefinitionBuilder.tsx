import { useEffect, useMemo, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  GripVertical,
  Plus,
  X,
} from 'lucide-react'
import type { DefinitionCandidate } from '../api/client'
import {
  assembleDefinitionsText,
  extractUniquePos,
  formatSingleDefinition,
  hasBilingualDefinitions,
  normalizeDefinitionCandidates,
  type DefinitionDisplayMode,
  type DefinitionJoinStyle,
  type NormalizedDefinitionItem,
} from '../utils/definitionFormat'
import { getSourceColorStyle } from '../utils/sourceColors'

const MAX_VISIBLE_DEFINITIONS = 12

interface DefinitionBuilderProps {
  proposalId: string
  definitionItems?: DefinitionCandidate[]
  legacyDefinitions?: string[]
  orderedSourceIds: string[]
  currentDraft: string
  includePosPrefix: boolean
  templateMapsPos?: boolean
  exampleCountBySenseKey?: Record<string, number>
  onIncludePosPrefixChange: (next: boolean) => void
  onSelectedItemsChange?: (items: NormalizedDefinitionItem[]) => void
  onAutoSyncPos?: (nextPos: string) => void
  onApplyDefinition: (nextText: string) => void
  onOpenRawHtml: () => void
}

const MODE_OPTIONS: { key: DefinitionDisplayMode; label: string }[] = [
  { key: 'bilingual', label: '双解' },
  { key: 'translation', label: '仅译文' },
  { key: 'original', label: '仅原释' },
]

export function DefinitionBuilder({
  proposalId,
  definitionItems,
  legacyDefinitions,
  orderedSourceIds,
  currentDraft,
  includePosPrefix,
  templateMapsPos = false,
  exampleCountBySenseKey,
  onIncludePosPrefixChange,
  onSelectedItemsChange,
  onAutoSyncPos,
  onApplyDefinition,
  onOpenRawHtml,
}: DefinitionBuilderProps) {
  const [expanded, setExpanded] = useState(false)
  const [sourceFilter, setSourceFilter] = useState<string>('all')
  const [posFilter, setPosFilter] = useState<string>('all')
  const [displayMode, setDisplayMode] = useState<DefinitionDisplayMode>('bilingual')
  const [joinStyle, setJoinStyle] = useState<DefinitionJoinStyle>('newline')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [dragIdx, setDragIdx] = useState<number | null>(null)

  const allItems = useMemo(
    () => normalizeDefinitionCandidates(definitionItems, legacyDefinitions),
    [definitionItems, legacyDefinitions],
  )

  // Collapse & reset transient filter/selection when switching to another proposal
  useEffect(() => {
    setExpanded(false)
    setSourceFilter('all')
    setPosFilter('all')
    setSelectedIds([])
    setDragIdx(null)
  }, [proposalId])

  // Prune any selected IDs that disappeared (e.g. after on_demand rollback or reaggregate)
  useEffect(() => {
    const validSet = new Set(allItems.map((i) => i.id))
    setSelectedIds((prev) => {
      const next = prev.filter((id) => validSet.has(id))
      return next.length === prev.length ? prev : next
    })
  }, [allItems])

  const sources = useMemo(() => {
    const seen = new Map<string, string>()
    for (const item of allItems) {
      if (!seen.has(item.sourceDict)) {
        seen.set(item.sourceDict, item.sourceLabel)
      }
    }
    return Array.from(seen.entries()).map(([id, label]) => ({ id, label }))
  }, [allItems])

  const posOptions = useMemo(() => {
    const seen: string[] = []
    for (const item of allItems) {
      if (item.pos && !seen.includes(item.pos)) {
        seen.push(item.pos)
      }
    }
    return seen
  }, [allItems])

  const isBilingualAvailable = useMemo(() => hasBilingualDefinitions(allItems), [allItems])

  const filteredItems = useMemo(() => {
    return allItems.filter((item) => {
      if (sourceFilter !== 'all' && item.sourceDict !== sourceFilter) return false
      if (posFilter !== 'all' && item.pos !== posFilter) return false
      return true
    })
  }, [allItems, posFilter, sourceFilter])

  const visibleItems = useMemo(
    () => filteredItems.slice(0, MAX_VISIBLE_DEFINITIONS),
    [filteredItems],
  )
  const truncatedCount = Math.max(0, filteredItems.length - visibleItems.length)

  const itemById = useMemo(() => {
    const map = new Map<string, NormalizedDefinitionItem>()
    for (const item of allItems) map.set(item.id, item)
    return map
  }, [allItems])

  const selectedItems = useMemo(
    () =>
      selectedIds
        .map((id) => itemById.get(id))
        .filter((x): x is NormalizedDefinitionItem => Boolean(x)),
    [itemById, selectedIds],
  )

  useEffect(() => {
    onSelectedItemsChange?.(selectedItems)
  }, [onSelectedItemsChange, selectedItems])

  if (allItems.length === 0) {
    return null
  }

  const syncSelectedToEditor = (
    nextIds: string[],
    nextMode: DefinitionDisplayMode = displayMode,
    nextJoin: DefinitionJoinStyle = joinStyle,
    nextIncludePos: boolean = includePosPrefix,
    syncPosField = false,
  ) => {
    const resolved = nextIds
      .map((id) => itemById.get(id))
      .filter((x): x is NormalizedDefinitionItem => Boolean(x))
    if (resolved.length === 0) return
    const assembled = assembleDefinitionsText(resolved, nextMode, nextJoin, nextIncludePos)
    if (assembled) {
      onApplyDefinition(assembled)
    }
    if (syncPosField) {
      const nextPos = extractUniquePos(resolved)
      if (nextPos) {
        onAutoSyncPos?.(nextPos)
      }
    }
  }

  const handleToggleItem = (id: string) => {
    const exists = selectedIds.includes(id)
    const nextIds = exists ? selectedIds.filter((x) => x !== id) : [...selectedIds, id]
    setSelectedIds(nextIds)
    syncSelectedToEditor(nextIds, displayMode, joinStyle, includePosPrefix, true)
  }

  const handleMoveSelected = (fromIdx: number, toIdx: number) => {
    if (fromIdx === toIdx || toIdx < 0 || toIdx >= selectedIds.length) return
    const nextIds = [...selectedIds]
    const [moved] = nextIds.splice(fromIdx, 1)
    nextIds.splice(toIdx, 0, moved)
    setSelectedIds(nextIds)
    syncSelectedToEditor(nextIds, displayMode, joinStyle, includePosPrefix, true)
  }

  const handleModeChange = (nextMode: DefinitionDisplayMode) => {
    setDisplayMode(nextMode)
    if (selectedIds.length > 0) {
      syncSelectedToEditor(selectedIds, nextMode, joinStyle, includePosPrefix)
    }
  }

  const handleJoinStyleChange = (nextJoin: DefinitionJoinStyle) => {
    setJoinStyle(nextJoin)
    if (selectedIds.length > 0) {
      syncSelectedToEditor(selectedIds, displayMode, nextJoin, includePosPrefix)
    }
  }

  const handleTogglePosPrefix = () => {
    const nextIncludePos = !includePosPrefix
    onIncludePosPrefixChange(nextIncludePos)
    if (selectedIds.length > 0) {
      syncSelectedToEditor(selectedIds, displayMode, joinStyle, nextIncludePos)
    }
  }

  const handleInsertSingle = (item: NormalizedDefinitionItem) => {
    const formatted = formatSingleDefinition(item, displayMode, includePosPrefix)
    if (!formatted) return
    const sep = joinStyle === 'newline' ? '\n' : '; '
    const trimmed = currentDraft.trim()
    if (!trimmed) {
      onApplyDefinition(formatted)
      return
    }
    if (trimmed.includes(formatted)) return
    onApplyDefinition(`${trimmed}${sep}${formatted}`)
  }

  return (
    <div className="rounded-lg border border-stone-200/80 dark:border-stone-800 bg-stone-50/70 dark:bg-stone-950/50">
      {/* Compact Always-Closed-By-Default Header Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-2.5 py-1.5">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="inline-flex items-center gap-1.5 text-[11px] font-medium text-stone-600 dark:text-stone-300 hover:text-stone-900 dark:hover:text-stone-100 transition cursor-pointer"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-stone-400" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-stone-400" />
          )}
          <span>结构化义项候选</span>
          <span className="rounded-full bg-stone-200/80 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono tabular-nums text-stone-600 dark:text-stone-300">
            {allItems.length > MAX_VISIBLE_DEFINITIONS
              ? `${MAX_VISIBLE_DEFINITIONS}/${allItems.length}`
              : allItems.length}
          </span>
          {selectedIds.length > 0 && (
            <span className="rounded-full bg-stone-900 dark:bg-stone-100 px-1.5 py-0.2 text-[10px] font-medium text-white dark:text-stone-900">
              已选 {selectedIds.length}
            </span>
          )}
        </button>

        <div className="flex items-center gap-1.5">
          {!expanded && (
            <div className="hidden sm:flex items-center gap-1">
              {sources.slice(0, 4).map((src) => {
                const style = getSourceColorStyle(src.id, orderedSourceIds)
                return (
                  <span
                    key={src.id}
                    className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.2 text-[10px] font-medium ${style.badge}`}
                  >
                    <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} />
                    {src.label}
                  </span>
                )
              })}
            </div>
          )}

          {expanded && isBilingualAvailable && (
            <div className="inline-flex rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 p-0.5 text-[10px]">
              {MODE_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => handleModeChange(opt.key)}
                  className={`rounded px-1.5 py-0.5 font-medium transition cursor-pointer ${
                    displayMode === opt.key
                      ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900'
                      : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}

          {expanded && posOptions.length > 0 && (
            <button
              type="button"
              onClick={handleTogglePosPrefix}
              title={
                templateMapsPos
                  ? '当前 Anki 模板已映射独立 pos 字段，默认关闭释义词性前缀；点击可切换'
                  : '控制勾选/插入义项时是否在释义前自动附带词性前缀'
              }
              className={`rounded-md border px-2 py-0.5 text-[10px] font-medium transition cursor-pointer ${
                includePosPrefix
                  ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                  : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
              }`}
            >
              词性前缀:{includePosPrefix ? '开' : '关'}
            </button>
          )}

          {expanded && (
            <div className="inline-flex rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 p-0.5 text-[10px]">
              <button
                type="button"
                onClick={() => handleJoinStyleChange('newline')}
                className={`rounded px-1.5 py-0.5 font-medium transition cursor-pointer ${
                  joinStyle === 'newline'
                    ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900'
                    : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
                }`}
              >
                换行
              </button>
              <button
                type="button"
                onClick={() => handleJoinStyleChange('semicolon')}
                className={`rounded px-1.5 py-0.5 font-medium transition cursor-pointer ${
                  joinStyle === 'semicolon'
                    ? 'bg-stone-900 text-white dark:bg-stone-100 dark:text-stone-900'
                    : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
                }`}
              >
                分号
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Expanded Compact Candidate Picker */}
      {expanded && (
        <div className="border-t border-stone-200/80 dark:border-stone-800 px-2.5 py-2 space-y-2">
          {/* Filter Chips Row (Sources + POS) */}
          {(sources.length > 1 || posOptions.length > 0) && (
            <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
              {sources.length > 1 && (
                <div className="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setSourceFilter('all')}
                    className={`rounded-full border px-2 py-0.5 font-medium transition cursor-pointer ${
                      sourceFilter === 'all'
                        ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                        : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
                    }`}
                  >
                    全部词典
                  </button>
                  {sources.map((src) => {
                    const active = sourceFilter === src.id
                    const colorStyle = getSourceColorStyle(src.id, orderedSourceIds)
                    return (
                      <button
                        key={src.id}
                        type="button"
                        onClick={() => setSourceFilter(active ? 'all' : src.id)}
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-medium transition cursor-pointer ${
                          active
                            ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-950'
                            : `${colorStyle.badge} opacity-85 hover:opacity-100`
                        }`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${colorStyle.dot}`} />
                        {src.label}
                      </button>
                    )
                  })}
                </div>
              )}

              {posOptions.length > 0 && (
                <div className="flex flex-wrap items-center gap-1">
                  {sources.length > 1 && (
                    <span className="text-stone-300 dark:text-stone-700 select-none">|</span>
                  )}
                  <button
                    type="button"
                    onClick={() => setPosFilter('all')}
                    className={`rounded border px-1.5 py-0.5 font-mono transition cursor-pointer ${
                      posFilter === 'all'
                        ? 'border-stone-800 bg-stone-800 text-white dark:border-stone-200 dark:bg-stone-200 dark:text-stone-900'
                        : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-500 dark:text-stone-400'
                    }`}
                  >
                    全部词性
                  </button>
                  {posOptions.slice(0, 8).map((pos) => {
                    const active = posFilter === pos
                    return (
                      <button
                        key={pos}
                        type="button"
                        onClick={() => setPosFilter(active ? 'all' : pos)}
                        title={pos}
                        className={`rounded border px-1.5 py-0.5 font-mono max-w-[120px] truncate transition cursor-pointer ${
                          active
                            ? 'border-stone-800 bg-stone-800 text-white dark:border-stone-200 dark:bg-stone-200 dark:text-stone-900'
                            : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-600 dark:text-stone-300 hover:border-stone-400'
                        }`}
                      >
                        {pos}
                      </button>
                    )
                  })}
                </div>
              )}
            </div>
          )}

          {/* Selected Order & Drag-to-Reorder Bar */}
          {selectedItems.length > 0 && (
            <div className="rounded-md border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-1.5 space-y-1.5">
              <div className="flex items-center justify-between text-[10px] text-stone-500 dark:text-stone-400">
                <span>已勾选顺序（可拖拽或上下微调，自动组装至下方编辑区）</span>
                <button
                  type="button"
                  onClick={() => setSelectedIds([])}
                  className="text-stone-400 hover:text-stone-700 dark:hover:text-stone-200 cursor-pointer"
                >
                  清空勾选
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {selectedItems.map((item, idx) => {
                  const preview = formatSingleDefinition(item, displayMode, includePosPrefix)
                  return (
                    <div
                      key={item.id}
                      draggable
                      onDragStart={() => setDragIdx(idx)}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={() => {
                        if (dragIdx !== null && dragIdx !== idx) {
                          handleMoveSelected(dragIdx, idx)
                        }
                        setDragIdx(null)
                      }}
                      onDragEnd={() => setDragIdx(null)}
                      className={`inline-flex items-center gap-1 max-w-full rounded-md border px-1.5 py-0.5 text-[11px] transition ${
                        dragIdx === idx
                          ? 'border-stone-500 bg-stone-100 dark:bg-stone-800 opacity-70'
                          : 'border-stone-300 dark:border-stone-700 bg-stone-50 dark:bg-stone-800/80 text-stone-800 dark:text-stone-100'
                      }`}
                    >
                      <GripVertical className="h-3 w-3 text-stone-400 cursor-grab shrink-0" />
                      <span className="font-mono text-[10px] text-stone-400">{idx + 1}.</span>
                      <span className="truncate max-w-[200px]" title={preview}>
                        {preview}
                      </span>
                      {selectedItems.length > 1 && (
                        <>
                          <button
                            type="button"
                            disabled={idx === 0}
                            onClick={() => handleMoveSelected(idx, idx - 1)}
                            title="前移"
                            className="p-0.5 text-stone-400 hover:text-stone-700 dark:hover:text-stone-200 disabled:opacity-25 cursor-pointer"
                          >
                            <ArrowUp className="h-2.5 w-2.5" />
                          </button>
                          <button
                            type="button"
                            disabled={idx === selectedItems.length - 1}
                            onClick={() => handleMoveSelected(idx, idx + 1)}
                            title="后移"
                            className="p-0.5 text-stone-400 hover:text-stone-700 dark:hover:text-stone-200 disabled:opacity-25 cursor-pointer"
                          >
                            <ArrowDown className="h-2.5 w-2.5" />
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        onClick={() => handleToggleItem(item.id)}
                        title="取消勾选"
                        className="p-0.5 text-stone-400 hover:text-rose-600 dark:hover:text-rose-400 cursor-pointer"
                      >
                        <X className="h-2.5 w-2.5" />
                      </button>
                    </div>
                  )
                })}
              </div>
            </div>
          )}

          {/* Structured Sense Cards (Bounded Height + Max 12 Cap) */}
          <div className="max-h-56 overflow-y-auto space-y-1.5 pr-0.5">
            {visibleItems.map((item) => {
              const checkedIdx = selectedIds.indexOf(item.id)
              const isChecked = checkedIdx >= 0
              const colorStyle = getSourceColorStyle(item.sourceDict, orderedSourceIds)
              const showBilingualSplit =
                displayMode === 'bilingual' && Boolean(item.translation && item.originalText)
              const primaryText =
                displayMode === 'translation'
                  ? item.translation || item.originalText || item.text
                  : displayMode === 'original'
                    ? item.originalText || item.translation || item.text
                    : item.translation || item.text

              return (
                <div
                  key={item.id}
                  className={`rounded-lg border border-l-[3px] px-2.5 py-1.5 flex items-start gap-2 transition ${colorStyle.accentBorder} ${
                    isChecked
                      ? 'border-stone-900 dark:border-stone-200 bg-white dark:bg-stone-900 shadow-2xs'
                      : 'border-stone-200/90 dark:border-stone-800 bg-white/85 dark:bg-stone-900/75 hover:border-stone-300 dark:hover:border-stone-700'
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => handleToggleItem(item.id)}
                    className="flex-1 min-w-0 text-left flex items-start gap-2 cursor-pointer"
                  >
                    <span
                      className={`mt-0.5 h-4 w-4 rounded border flex items-center justify-center shrink-0 text-[10px] font-mono ${
                        isChecked
                          ? 'border-stone-900 bg-stone-900 text-white dark:border-stone-100 dark:bg-stone-100 dark:text-stone-900'
                          : 'border-stone-300 dark:border-stone-600 bg-white dark:bg-stone-950 text-transparent'
                      }`}
                    >
                      {isChecked ? checkedIdx + 1 : <Check className="h-2.5 w-2.5" />}
                    </span>
                    <div className="flex-1 min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1">
                        {item.pos && (
                          <span
                            title={item.pos}
                            className="rounded bg-stone-100 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono font-medium text-stone-600 dark:text-stone-300 max-w-[120px] truncate"
                          >
                            {item.pos}
                          </span>
                        )}
                        <span
                          className={`rounded border px-1.5 py-0.2 text-[10px] font-medium ${colorStyle.badge}`}
                        >
                          {item.sourceLabel}
                        </span>
                        {item.senseKey && (exampleCountBySenseKey?.[item.senseKey] ?? 0) > 0 && (
                          <span
                            title="该义项在下方例句池中有关联例句，勾选后将优先置顶"
                            className="rounded bg-indigo-50 dark:bg-indigo-950/60 border border-indigo-200/80 dark:border-indigo-800/80 px-1.5 py-0.2 text-[10px] font-mono text-indigo-700 dark:text-indigo-300"
                          >
                            {exampleCountBySenseKey![item.senseKey]} 例
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-stone-800 dark:text-stone-100 leading-snug break-words">
                        {primaryText}
                      </p>
                      {showBilingualSplit && item.originalText && (
                        <p className="text-[11px] text-stone-500 dark:text-stone-400 leading-snug break-words">
                          {item.originalText}
                        </p>
                      )}
                    </div>
                  </button>

                  <button
                    type="button"
                    onClick={() => handleInsertSingle(item)}
                    title="追加插入此条至释义编辑区（保留已有内容）"
                    className="shrink-0 mt-0.5 inline-flex items-center gap-0.5 rounded border border-stone-200 dark:border-stone-700 bg-stone-50 dark:bg-stone-800 px-1.5 py-0.5 text-[10px] font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 hover:text-stone-900 dark:hover:text-stone-100 transition cursor-pointer"
                  >
                    <Plus className="h-2.5 w-2.5" />
                    插入
                  </button>
                </div>
              )
            })}
          </div>

          {/* Overflow Truncation Footer -> Delegate Full Sense List to Raw HTML Escape Hatch */}
          {truncatedCount > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-stone-200/70 dark:border-stone-800 text-[11px] text-stone-500 dark:text-stone-400">
              <span>
                已截断隐藏其余 {truncatedCount} 条义项（仅显示前 {MAX_VISIBLE_DEFINITIONS}{' '}
                条），完整排版请查看原词典
              </span>
              <button
                type="button"
                onClick={onOpenRawHtml}
                className="inline-flex items-center gap-1 rounded border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 px-2 py-0.5 text-[10px] font-medium text-stone-700 dark:text-stone-200 hover:bg-stone-100 dark:hover:bg-stone-800 transition cursor-pointer"
              >
                <BookOpen className="h-3 w-3" />
                打开原词典
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
