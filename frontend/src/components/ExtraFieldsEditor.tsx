import { useEffect, useState } from 'react'
import { ChevronDown, ChevronRight, Lock, RotateCcw, StickyNote } from 'lucide-react'
import type { ProposalMode } from '../api/client'

export interface ResolvedExtraFieldItem {
  key: string
  label: string
  multiline: boolean
  placeholder: string
  ankiField: string | null
  reloomUpdatable: boolean
  originalValue?: string
}

interface ExtraFieldsEditorProps {
  proposalId: string
  mode: ProposalMode
  fields: ResolvedExtraFieldItem[]
  drafts: Record<string, string>
  onChange: (key: string, value: string) => void
  onBlur: (key: string) => void
  onRestoreReloomField: (key: string) => void
}

/**
 * Collapsed-by-default editor for declarative `anki.mappings.<lang>.editable_extra_fields`.
 * Renders nothing (`null`) when no editable extra fields are configured so the workbench
 * stays completely clutter-free by default.
 */
export function ExtraFieldsEditor({
  proposalId,
  mode,
  fields,
  drafts,
  onChange,
  onBlur,
  onRestoreReloomField,
}: ExtraFieldsEditorProps) {
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    setExpanded(false)
  }, [proposalId])

  if (fields.length === 0) {
    return null
  }

  const filledCount = fields.filter((f) => (drafts[f.key] ?? '').trim().length > 0).length
  const hasLockedReloom = mode === 'reloom' && fields.some((f) => !f.reloomUpdatable)

  return (
    <section className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-2xs overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-stone-600 dark:text-stone-300 hover:text-stone-900 dark:hover:text-stone-100 transition cursor-pointer"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-stone-400" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-stone-400" />
          )}
          <StickyNote className="h-3.5 w-3.5 text-stone-400 dark:text-stone-500" />
          <span>自维护字段</span>
          <span className="rounded-full bg-stone-100 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono tabular-nums text-stone-500 dark:text-stone-400">
            {fields.length}
          </span>
          {filledCount > 0 && (
            <span className="rounded-full bg-stone-900 dark:bg-stone-100 px-1.5 py-0.2 text-[10px] font-medium text-white dark:text-stone-900">
              已填 {filledCount}
            </span>
          )}
        </button>

        <div className="flex items-center gap-1.5 text-[10px] text-stone-400 dark:text-stone-500">
          {!expanded && (
            <span className="hidden sm:inline truncate max-w-[260px]">
              {fields.map((f) => f.label).join(' · ')}
            </span>
          )}
          {hasLockedReloom && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-200 dark:border-amber-800/80 bg-amber-50/80 dark:bg-amber-950/40 px-1.5 py-0.2 text-[10px] font-medium text-amber-800 dark:text-amber-300">
              <Lock className="h-2.5 w-2.5" />
              返工白名单保护
            </span>
          )}
        </div>
      </div>

      {expanded && (
        <div className="border-t border-stone-200/80 dark:border-stone-800 px-3.5 py-3 space-y-3 bg-stone-50/50 dark:bg-stone-950/40">
          {fields.map((field) => {
            const val = drafts[field.key] ?? ''
            const isReloom = mode === 'reloom'
            const isLocked = isReloom && !field.reloomUpdatable
            const isModifiedFromReloom =
              isReloom &&
              field.reloomUpdatable &&
              field.originalValue !== undefined &&
              val !== field.originalValue
            const inputId = `ankiloom-extra-${field.key}`

            return (
              <div key={field.key} className="space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <label
                      htmlFor={inputId}
                      className="text-xs font-medium text-stone-700 dark:text-stone-200"
                    >
                      {field.label}
                    </label>
                    {field.ankiField && (
                      <span className="rounded bg-stone-200/70 dark:bg-stone-800 px-1.5 py-0.2 text-[10px] font-mono text-stone-500 dark:text-stone-400">
                        {field.ankiField}
                      </span>
                    )}
                    {isLocked && (
                      <span
                        title="该字段未加入 reloom_updatable_fields 白名单，返工推送时绝不会覆盖 Anki 中的手写内容"
                        className="inline-flex items-center gap-1 rounded border border-amber-200 dark:border-amber-800/80 bg-amber-50 dark:bg-amber-950/50 px-1.5 py-0.2 text-[10px] font-medium text-amber-800 dark:text-amber-300"
                      >
                        <Lock className="h-2.5 w-2.5" />
                        受返工白名单保护（只读）
                      </span>
                    )}
                    {isReloom && field.reloomUpdatable && (
                      <span className="rounded border border-emerald-200 dark:border-emerald-800/80 bg-emerald-50/80 dark:bg-emerald-950/50 px-1.5 py-0.2 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                        已从 Anki 反填 · 返工将更新
                      </span>
                    )}
                  </div>

                  {isModifiedFromReloom && (
                    <button
                      type="button"
                      onClick={() => onRestoreReloomField(field.key)}
                      className="inline-flex items-center gap-1 rounded border border-amber-300 dark:border-amber-700 bg-white dark:bg-stone-900 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:text-amber-200 hover:bg-amber-50 dark:hover:bg-amber-950/60 transition cursor-pointer"
                    >
                      <RotateCcw className="h-2.5 w-2.5" />
                      恢复原卡内容
                    </button>
                  )}
                </div>

                {field.multiline ? (
                  <textarea
                    id={inputId}
                    rows={2}
                    disabled={isLocked}
                    value={val}
                    onChange={(e) => onChange(field.key, e.target.value)}
                    onBlur={() => onBlur(field.key)}
                    placeholder={
                      isLocked
                        ? '（Anki 原卡该字段为空；当前受返工白名单保护不可写回）'
                        : field.placeholder || `输入 ${field.label}...`
                    }
                    className={`w-full resize-y rounded-lg border px-2.5 py-1.5 text-xs leading-relaxed transition focus:outline-none ${
                      isLocked
                        ? 'border-stone-200/80 dark:border-stone-800 bg-stone-100/80 dark:bg-stone-900/60 text-stone-500 dark:text-stone-400 cursor-not-allowed'
                        : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-800 dark:text-stone-100 placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:border-stone-400 dark:focus:border-stone-500'
                    }`}
                  />
                ) : (
                  <input
                    id={inputId}
                    type="text"
                    disabled={isLocked}
                    value={val}
                    onChange={(e) => onChange(field.key, e.target.value)}
                    onBlur={() => onBlur(field.key)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
                        e.currentTarget.blur()
                      }
                    }}
                    placeholder={
                      isLocked
                        ? '（受返工白名单保护不可写回）'
                        : field.placeholder || `输入 ${field.label}...`
                    }
                    className={`w-full rounded-lg border px-2.5 py-1.5 text-xs transition focus:outline-none ${
                      isLocked
                        ? 'border-stone-200/80 dark:border-stone-800 bg-stone-100/80 dark:bg-stone-900/60 text-stone-500 dark:text-stone-400 cursor-not-allowed'
                        : 'border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-900 text-stone-800 dark:text-stone-100 placeholder:text-stone-400 dark:placeholder:text-stone-500 focus:border-stone-400 dark:focus:border-stone-500'
                    }`}
                  />
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
