import { useEffect, useMemo, useState } from 'react'
import {
  BookOpen,
  ChevronDown,
  ChevronRight,
  Eye,
  Moon,
  Sun,
  Volume2,
  X,
} from 'lucide-react'
import {
  api,
  type AnkiPreviewTemplate,
  type CardProposal,
  type RawHtmlEntry,
} from '../api/client'
import { buildAnkiPreviewIframeDoc, renderAnkiMustache } from '../utils/mustachePreview'
import { getSourceColorStyle } from '../utils/sourceColors'

export type ReferenceTab = 'raw' | 'preview'

interface ReferencePaneProps {
  proposal: CardProposal | null
  ipaDraft: string
  posDraft: string
  definitionDraft: string
  extraDrafts: Record<string, string>
  rawEntries: RawHtmlEntry[]
  rawLoading: boolean
  activeTab: ReferenceTab
  onTabChange: (tab: ReferenceTab) => void
  variant: 'docked' | 'drawer'
  open: boolean
  isDark: boolean
  configRevision: number
  playingTarget: string | null
  orderedSourceIds: string[]
  onPlayWordAudio: () => void
  onReplayPrimary: () => void
  onPlayVirtualUri: (uri: string, targetKey: string, fallbackText?: string) => void
  onClose: () => void
}

function escapeAttr(val: string): string {
  return val.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;')
}

function wrapRawHtml(entry: RawHtmlEntry, isDark: boolean): string {
  const palette = isDark
    ? {
        bg: '#1c1917',
        text: '#e7e5e4',
        muted: '#a8a29e',
        border: '#44403c',
        link: '#38bdf8',
        subtleBg: '#292524',
      }
    : {
        bg: '#fafaf9',
        text: '#292524',
        muted: '#57534e',
        border: '#e7e5e4',
        link: '#0369a1',
        subtleBg: '#f5f5f4',
      }

  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const toAbs = (url: string) =>
    url.startsWith('http://') || url.startsWith('https://') ? url : `${origin}${url}`

  const baseTag = entry.asset_base_url
    ? `<base href="${escapeAttr(toAbs(entry.asset_base_url))}" />`
    : ''
  const cssTags = (entry.css_urls ?? [])
    .map((u) => `<link rel="stylesheet" href="${escapeAttr(toAbs(u))}" />`)
    .join('\n')
  const jsTags = (entry.js_urls ?? [])
    .map((u) => `<script defer src="${escapeAttr(toAbs(u))}"></script>`)
    .join('\n')

  const dictIdJson = JSON.stringify(entry.dict_id)

  return `<!doctype html>
<html>
<head>
<meta charset="utf-8" />
${baseTag}
<style>
  :root {
    --al-bg: ${palette.bg};
    --al-text: ${palette.text};
    --al-muted: ${palette.muted};
    --al-border: ${palette.border};
    --al-link: ${palette.link};
    --al-subtle-bg: ${palette.subtleBg};
  }
  * { box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans", sans-serif;
    font-size: 13px;
    line-height: 1.62;
    color: ${palette.text};
    padding: 12px 14px;
    margin: 0;
    background: ${palette.bg};
    word-break: break-word;
  }
  h1, h2, h3, h4 { margin: 0.6em 0 0.35em; line-height: 1.3; }
  p, div { margin-bottom: 0.25em; }
  ul, ol { padding-left: 1.35em; margin: 0.35em 0; }
  li { margin-bottom: 0.25em; }
  hr { border: 0; border-top: 1px solid ${palette.border}; margin: 0.75em 0; }
  img { max-width: 100%; height: auto; border-radius: 4px; }
  a { color: ${palette.link}; text-decoration: none; }
  table { border-collapse: collapse; width: 100%; margin: 0.5em 0; font-size: 12px; }
  th, td { border: 1px solid ${palette.border}; padding: 4px 6px; text-align: left; }
  blockquote {
    margin: 0.4em 0;
    padding: 4px 10px;
    border-left: 3px solid ${palette.border};
    background: ${palette.subtleBg};
    color: ${palette.muted};
  }
</style>
${cssTags}
</head>
<body>
${entry.html}
${jsTags}
<script>
  document.addEventListener('click', function (ev) {
    var link = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
    if (!link) return;
    var href = link.getAttribute('href') || '';
    var low = href.toLowerCase();
    if (
      low.indexOf('sound://') === 0 ||
      low.indexOf('local://') === 0 ||
      low.indexOf('mdd://') === 0 ||
      low.indexOf('tts://') === 0 ||
      low.indexOf('anki://') === 0
    ) {
      ev.preventDefault();
      window.parent.postMessage({ type: 'ankiloom:play-raw-sound', dictId: ${dictIdJson}, href: href }, '*');
    }
  });
</script>
</body>
</html>`
}

export function ReferencePane({
  proposal,
  ipaDraft,
  posDraft,
  definitionDraft,
  extraDrafts,
  rawEntries,
  rawLoading,
  activeTab,
  onTabChange,
  variant,
  open,
  isDark,
  configRevision,
  playingTarget,
  orderedSourceIds,
  onPlayWordAudio,
  onReplayPrimary,
  onPlayVirtualUri,
  onClose,
}: ReferencePaneProps) {
  const [collapsedDicts, setCollapsedDicts] = useState<Record<string, boolean>>({})
  const [frontOpen, setFrontOpen] = useState(true)
  const [backOpen, setBackOpen] = useState(true)
  const [previewNight, setPreviewNight] = useState(isDark)
  const [frontFrameHeight, setFrontFrameHeight] = useState(140)
  const [backFrameHeight, setBackFrameHeight] = useState(280)

  // Unified Custom / AnkiConnect / Builtin template resolution & backend Jinja2 rendered fields
  const [previewTemplate, setPreviewTemplate] = useState<AnkiPreviewTemplate | null>(null)
  const [renderedFields, setRenderedFields] = useState<Record<string, string> | null>(null)

  useEffect(() => {
    setPreviewNight(isDark)
  }, [isDark])

  useEffect(() => {
    setCollapsedDicts({})
    setRenderedFields(null)
  }, [proposal?.proposal_id])

  // Listen to audio playback & iframe auto-height requests posted from sandboxed Raw HTML & Anki preview iframes
  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const data = ev.data as
        | {
            type?: string
            dictId?: string
            href?: string
            uri?: string
            side?: 'front' | 'back'
            height?: number
          }
        | null
      if (!data || typeof data !== 'object') return
      if (data.type === 'ankiloom:play-raw-sound' && data.dictId && data.href) {
        const href = data.href.trim()
        if (/^(local|mdd|tts|anki):\/\//i.test(href)) {
          onPlayVirtualUri(href, `raw-${data.dictId}`)
        } else {
          const rel = href.replace(/^sound:\/\//i, '').replace(/^\/+/, '').replaceAll('\\', '/')
          if (rel) {
            onPlayVirtualUri(`mdd://${data.dictId}/${rel}`, `raw-${data.dictId}`)
          }
        }
      } else if (data.type === 'ankiloom:play-preview-sound' && data.uri) {
        const isWordAudio =
          Boolean(proposal?.selected_fields.word_audio_uri) &&
          data.uri === proposal?.selected_fields.word_audio_uri
        const fallbackText = isWordAudio
          ? proposal?.selected_fields.headword
          : proposal?.selected_fields.example_text
        onPlayVirtualUri(data.uri, 'preview-sound', fallbackText)
      } else if (
        data.type === 'ankiloom:preview-height' &&
        typeof data.height === 'number' &&
        Number.isFinite(data.height)
      ) {
        if (data.side === 'front') {
          setFrontFrameHeight(Math.max(96, Math.min(280, Math.ceil(data.height) + 4)))
        } else if (data.side === 'back') {
          setBackFrameHeight(Math.max(160, Math.min(460, Math.ceil(data.height) + 4)))
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [
    onPlayVirtualUri,
    proposal?.selected_fields.example_text,
    proposal?.selected_fields.headword,
    proposal?.selected_fields.word_audio_uri,
  ])

  // Fetch preview template whenever language or config changes
  useEffect(() => {
    if (!open || !proposal) return
    let cancelled = false
    api
      .getAnkiPreviewTemplate(proposal.lang)
      .then((tpl) => {
        if (!cancelled) setPreviewTemplate(tpl)
      })
      .catch(() => {
        if (!cancelled) setPreviewTemplate(null)
      })
    return () => {
      cancelled = true
    }
  }, [open, proposal?.lang, configRevision])

  // Unified backend Jinja2 field rendering for ALL template sources (config / anki / builtin)
  const isCustomTemplate =
    previewTemplate !== null && previewTemplate.source !== 'builtin'

  const extraDraftsSignature = useMemo(() => JSON.stringify(extraDrafts), [extraDrafts])

  useEffect(() => {
    if (!open || !proposal || activeTab !== 'preview') {
      return
    }
    let cancelled = false
    const timer = window.setTimeout(() => {
      const hasExtraDrafts = Object.keys(extraDrafts).length > 0
      api
        .previewProposalFields(proposal.proposal_id, {
          pos: posDraft,
          definition: definitionDraft,
          ipa: ipaDraft,
          word_audio_uri: proposal.selected_fields.word_audio_uri,
          example_text: proposal.selected_fields.example_text,
          example_translation: proposal.selected_fields.example_translation,
          example_audio_uri: proposal.selected_fields.example_audio_uri,
          ...(hasExtraDrafts ? { extra: extraDrafts } : {}),
        })
        .then((res) => {
          if (!cancelled) setRenderedFields(res.fields)
        })
        .catch(() => {
          if (!cancelled) setRenderedFields(null)
        })
    }, 150)

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [
    activeTab,
    configRevision,
    definitionDraft,
    extraDraftsSignature,
    ipaDraft,
    open,
    posDraft,
    previewTemplate,
    proposal?.proposal_id,
    proposal?.selected_fields.example_audio_uri,
    proposal?.selected_fields.example_text,
    proposal?.selected_fields.example_translation,
    proposal?.selected_fields.word_audio_uri,
  ])

  const entryKeys = useMemo(
    () => rawEntries.map((e) => `${e.dict_id}:${e.entry_key}`),
    [rawEntries],
  )
  const allRawCollapsed =
    entryKeys.length > 0 && entryKeys.every((k) => Boolean(collapsedDicts[k]))

  const toggleAllRaw = () => {
    const nextCollapsed = !allRawCollapsed
    const nextMap: Record<string, boolean> = {}
    for (const key of entryKeys) {
      nextMap[key] = nextCollapsed
    }
    setCollapsedDicts(nextMap)
  }

  const notesValue = (() => {
    if (!proposal) return ''
    if (extraDrafts.notes && extraDrafts.notes.trim() !== '') {
      return extraDrafts.notes.trim()
    }
    const extraNotes = proposal.selected_fields.extra?.notes
    if (extraNotes !== null && extraNotes !== undefined && String(extraNotes).trim() !== '') {
      return String(extraNotes).trim()
    }
    const rawNotes = proposal.raw_row?.notes
    if (rawNotes !== null && rawNotes !== undefined && String(rawNotes).trim() !== '') {
      return String(rawNotes).trim()
    }
    return proposal.context_hint?.trim() || ''
  })()

  const headword = proposal?.selected_fields.headword || ''
  const ipa = ipaDraft || proposal?.selected_fields.ipa || ''
  const wordAudioUri = proposal?.selected_fields.word_audio_uri || null
  const exampleText = proposal?.selected_fields.example_text || ''
  const exampleTrans = proposal?.selected_fields.example_translation || ''
  const exampleAudioUri = proposal?.selected_fields.example_audio_uri || null

  const fallbackFieldsMap = useMemo(
    () => ({
      Word: headword,
      IPA: ipa,
      WordAudio: wordAudioUri ? `[sound:${wordAudioUri}]` : '',
      Meaning: definitionDraft,
      Sentence: exampleText,
      SentenceTrans: exampleTrans,
      SentenceAudio: exampleAudioUri ? `[sound:${exampleAudioUri}]` : '',
      Notes: notesValue,
    }),
    [definitionDraft, exampleAudioUri, exampleText, exampleTrans, headword, ipa, notesValue, wordAudioUri],
  )

  const renderedPreviewDocs = useMemo(() => {
    if (!previewTemplate) return null
    const fields = renderedFields ?? fallbackFieldsMap
    const { frontHtml, backHtml } = renderAnkiMustache(
      previewTemplate.front,
      previewTemplate.back,
      fields,
    )
    return {
      frontDoc: buildAnkiPreviewIframeDoc(frontHtml, previewTemplate.css, previewNight, 'front'),
      backDoc: buildAnkiPreviewIframeDoc(backHtml, previewTemplate.css, previewNight, 'back'),
    }
  }, [fallbackFieldsMap, previewNight, previewTemplate, renderedFields])

  if (!open) {
    return null
  }

  const renderFrontInner = () => (
    <>
      <div className="al-word">{headword || '—'}</div>
      {(ipa || wordAudioUri) && (
        <div className="al-meta">
          {ipa && <span>{ipa}</span>}
          {wordAudioUri && (
            <button
              type="button"
              onClick={onPlayWordAudio}
              title="试听单词发音 (W)"
              className={`al-audio-pill ${playingTarget === 'word' ? 'is-playing' : ''}`}
            >
              <Volume2 className="h-3.5 w-3.5" />
              <span>单词音</span>
            </button>
          )}
        </div>
      )}
    </>
  )

  const templateSourceLabel =
    previewTemplate?.source === 'config'
      ? '自定义配置'
      : previewTemplate?.source === 'anki'
        ? 'Anki 实时'
        : previewTemplate?.source === 'anki_cache'
          ? 'Anki 缓存'
          : '内置模板'

  const panelContent = (
    <aside
      aria-label="原词典与 Anki 实景预览"
      className={
        variant === 'docked'
          ? 'w-[38%] min-[1440px]:w-[32%] min-w-[330px] max-w-[540px] shrink-0 h-full border-l border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 flex flex-col min-h-0'
          : 'relative z-30 w-[440px] max-w-[94vw] h-full border-l border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 shadow-2xl flex flex-col min-h-0'
      }
    >
      {/* Top Tab Header */}
      <div className="shrink-0 border-b border-stone-200 dark:border-stone-800 px-3 py-2 flex items-center justify-between gap-2">
        <div className="grid grid-cols-2 flex-1 rounded-lg bg-stone-100 dark:bg-stone-800 p-0.5 text-xs font-medium">
          <button
            type="button"
            onClick={() => onTabChange('raw')}
            className={`inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 px-2 transition cursor-pointer ${
              activeTab === 'raw'
                ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-2xs'
                : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
            }`}
          >
            <BookOpen className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">原词典排版</span>
            {rawEntries.length > 0 && (
              <span className="rounded-full bg-stone-200/80 dark:bg-stone-700 px-1.5 text-[10px] font-mono tabular-nums">
                {rawEntries.length}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => onTabChange('preview')}
            className={`inline-flex items-center justify-center gap-1.5 rounded-md py-1.5 px-2 transition cursor-pointer ${
              activeTab === 'preview'
                ? 'bg-white dark:bg-stone-900 text-stone-900 dark:text-stone-100 shadow-2xs'
                : 'text-stone-500 dark:text-stone-400 hover:text-stone-800 dark:hover:text-stone-200'
            }`}
          >
            <Eye className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">Anki 实景预览</span>
          </button>
        </div>

        <button
          type="button"
          onClick={onClose}
          title="收起参考栏 (R)"
          aria-label="收起右侧参考与预览栏"
          className="rounded-md p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 dark:hover:bg-stone-800 dark:hover:text-stone-200 transition cursor-pointer shrink-0"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Tab 1: Raw Dictionary HTML */}
      {activeTab === 'raw' ? (
        <div className="flex-1 min-h-0 flex flex-col bg-stone-50/70 dark:bg-stone-950/60">
          <div className="shrink-0 px-3 py-1.5 border-b border-stone-200/70 dark:border-stone-800/80 flex items-center justify-between text-[11px] text-stone-500 dark:text-stone-400">
            <span className="truncate">点击词典标题可单独折叠 / 展开</span>
            {rawEntries.length > 0 && (
              <button
                type="button"
                onClick={toggleAllRaw}
                className="shrink-0 rounded px-1.5 py-0.5 hover:bg-stone-200/70 dark:hover:bg-stone-800 text-stone-600 dark:text-stone-300 font-medium cursor-pointer"
              >
                {allRawCollapsed ? '全部展开' : '全部折叠'}
              </button>
            )}
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2.5">
            {!proposal ? (
              <div className="py-12 text-center text-xs text-stone-400 dark:text-stone-500">
                选中词条后自动加载原词典 HTML
              </div>
            ) : rawLoading ? (
              <div className="py-12 text-center text-xs text-stone-400 dark:text-stone-500">
                正在加载原始词典条目...
              </div>
            ) : rawEntries.length === 0 ? (
              <div className="py-12 text-center text-xs text-stone-400 dark:text-stone-500">
                当前词头无本地原词典 HTML 记录
              </div>
            ) : (
              rawEntries.map((entry) => {
                const key = `${entry.dict_id}:${entry.entry_key}`
                const isCollapsed = Boolean(collapsedDicts[key])
                const colorStyle = getSourceColorStyle(entry.dict_id, orderedSourceIds)
                const hasCss = (entry.css_urls?.length ?? 0) > 0
                const hasJs = (entry.js_urls?.length ?? 0) > 0

                return (
                  <div
                    key={key}
                    className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 overflow-hidden shadow-2xs"
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setCollapsedDicts((prev) => ({ ...prev, [key]: !prev[key] }))
                      }
                      className="w-full border-b border-stone-100 dark:border-stone-800 bg-stone-50/90 dark:bg-stone-900 px-3 py-2 flex items-center justify-between gap-2 hover:bg-stone-100/80 dark:hover:bg-stone-800/70 transition cursor-pointer"
                    >
                      <div className="flex items-center gap-1.5 min-w-0">
                        {isCollapsed ? (
                          <ChevronRight className="h-3.5 w-3.5 text-stone-400 shrink-0" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5 text-stone-400 shrink-0" />
                        )}
                        <span className={`h-2 w-2 rounded-full shrink-0 ${colorStyle.dot}`} />
                        <span
                          className={`rounded border px-1.5 py-0.2 text-[10px] font-mono font-medium truncate ${colorStyle.badge}`}
                        >
                          {entry.dict_id}
                        </span>
                        {hasCss && (
                          <span className="rounded bg-stone-200/70 dark:bg-stone-800 px-1 py-0.2 text-[9px] font-mono text-stone-600 dark:text-stone-400">
                            CSS
                          </span>
                        )}
                        {hasJs && (
                          <span className="rounded bg-stone-200/70 dark:bg-stone-800 px-1 py-0.2 text-[9px] font-mono text-stone-600 dark:text-stone-400">
                            JS
                          </span>
                        )}
                      </div>
                      <span className="text-[11px] font-mono text-stone-500 dark:text-stone-400 truncate">
                        {entry.entry_key}
                      </span>
                    </button>

                    {!isCollapsed && (
                      <iframe
                        title={`raw-${entry.dict_id}-${entry.entry_key}`}
                        sandbox="allow-scripts"
                        srcDoc={wrapRawHtml(entry, isDark)}
                        className="w-full h-[380px] border-0 bg-stone-50 dark:bg-stone-900 block"
                      />
                    )}
                  </div>
                )
              })
            )}
          </div>
        </div>
      ) : (
        /* Tab 2: Live WYSIWYG Anki Preview (Built-in or Custom / AnkiConnect Template) */
        <div className="flex-1 min-h-0 flex flex-col bg-stone-50/70 dark:bg-stone-950/60">
          <div className="shrink-0 px-3 py-1.5 border-b border-stone-200/70 dark:border-stone-800/80 flex items-center justify-between gap-2 text-[11px] text-stone-500 dark:text-stone-400">
            <span
              className="font-mono text-[10px] text-stone-500 dark:text-stone-400 truncate"
              title={`${previewTemplate?.deck ? `${previewTemplate.deck} · ` : ''}${previewTemplate?.note_type || 'AnkiLoom_Basic'} · ${templateSourceLabel}`}
            >
              {previewTemplate?.deck ? `${previewTemplate.deck} · ` : ''}
              {previewTemplate?.note_type || 'AnkiLoom_Basic'} · {templateSourceLabel}
            </span>
            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={() => setPreviewNight((v) => !v)}
                className="inline-flex items-center gap-1 rounded border border-stone-200 dark:border-stone-700 bg-white dark:bg-stone-800 px-2 py-0.5 text-[10px] font-medium text-stone-600 dark:text-stone-300 hover:bg-stone-100 dark:hover:bg-stone-700 cursor-pointer"
                title="切换 Anki 卡片日间 / 夜间预览"
              >
                {previewNight ? (
                  <>
                    <Moon className="h-3 w-3 text-amber-400" />
                    夜间卡面
                  </>
                ) : (
                  <>
                    <Sun className="h-3 w-3 text-amber-500" />
                    日间卡面
                  </>
                )}
              </button>
              <button
                type="button"
                onClick={() => {
                  const shouldOpen = !(frontOpen && backOpen)
                  setFrontOpen(shouldOpen)
                  setBackOpen(shouldOpen)
                }}
                className="rounded px-1.5 py-0.5 hover:bg-stone-200/70 dark:hover:bg-stone-800 text-stone-600 dark:text-stone-300 font-medium cursor-pointer"
              >
                {frontOpen && backOpen ? '全部折叠' : '全部展开'}
              </button>
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-3">
            {!proposal ? (
              <div className="py-12 text-center text-xs text-stone-400 dark:text-stone-500">
                选中词条后展示 Anki 正反面实景效果
              </div>
            ) : (
              <>
                {/* Collapsible Front Side */}
                <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 overflow-hidden shadow-2xs">
                  <button
                    type="button"
                    onClick={() => setFrontOpen((v) => !v)}
                    className="w-full border-b border-stone-100 dark:border-stone-800 bg-stone-50/90 dark:bg-stone-900 px-3 py-2 flex items-center justify-between text-xs font-semibold text-stone-700 dark:text-stone-200 hover:bg-stone-100/80 dark:hover:bg-stone-800/70 transition cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      {frontOpen ? (
                        <ChevronDown className="h-3.5 w-3.5 text-stone-400" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-stone-400" />
                      )}
                      正面（Front）
                    </span>
                    <span className="text-[10px] font-mono font-normal text-stone-400">
                      {previewTemplate?.card_name || 'Recognition'}
                    </span>
                  </button>

                  {frontOpen && (
                    <div className="p-2.5 bg-stone-100/70 dark:bg-stone-950/70">
                      {renderedPreviewDocs ? (
                        <iframe
                          title="anki-preview-front"
                          sandbox="allow-scripts"
                          srcDoc={renderedPreviewDocs.frontDoc}
                          style={{ height: `${frontFrameHeight}px` }}
                          className="w-full rounded-lg border border-stone-200/80 dark:border-stone-800 block"
                        />
                      ) : (
                        <div
                          className={`ankiloom-preview-card rounded-lg border border-stone-200/80 dark:border-stone-800 ${
                            previewNight ? 'nightMode' : ''
                          }`}
                        >
                          {renderFrontInner()}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* Collapsible Back Side */}
                <div className="rounded-xl border border-stone-200 dark:border-stone-800 bg-white dark:bg-stone-900 overflow-hidden shadow-2xs">
                  <button
                    type="button"
                    onClick={() => setBackOpen((v) => !v)}
                    className="w-full border-b border-stone-100 dark:border-stone-800 bg-stone-50/90 dark:bg-stone-900 px-3 py-2 flex items-center justify-between text-xs font-semibold text-stone-700 dark:text-stone-200 hover:bg-stone-100/80 dark:hover:bg-stone-800/70 transition cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      {backOpen ? (
                        <ChevronDown className="h-3.5 w-3.5 text-stone-400" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-stone-400" />
                      )}
                      背面（Back）
                    </span>
                    <span className="text-[10px] font-mono font-normal text-stone-400">
                      {isCustomTemplate ? templateSourceLabel : 'Meaning / Sentence / Notes'}
                    </span>
                  </button>

                  {backOpen && (
                    <div className="p-2.5 bg-stone-100/70 dark:bg-stone-950/70">
                      {renderedPreviewDocs ? (
                        <iframe
                          title="anki-preview-back"
                          sandbox="allow-scripts"
                          srcDoc={renderedPreviewDocs.backDoc}
                          style={{ height: `${backFrameHeight}px` }}
                          className="w-full rounded-lg border border-stone-200/80 dark:border-stone-800 block"
                        />
                      ) : (
                        <div
                          className={`ankiloom-preview-card rounded-lg border border-stone-200/80 dark:border-stone-800 ${
                            previewNight ? 'nightMode' : ''
                          }`}
                        >
                          {renderFrontInner()}
                          <hr className="al-divider" />
                          <div className="al-meaning whitespace-pre-wrap">
                            {definitionDraft.trim() || (
                              <span className="opacity-45 italic">（待补充释义）</span>
                            )}
                          </div>

                          {exampleText.trim() && (
                            <div className="al-sentence-box">
                              <div className="al-sentence flex items-start justify-between gap-2">
                                <span>{exampleText}</span>
                                {exampleAudioUri && (
                                  <button
                                    type="button"
                                    onClick={onReplayPrimary}
                                    title="试听例句发音 (Space)"
                                    className="al-audio-pill shrink-0"
                                  >
                                    <Volume2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </div>
                              {exampleTrans.trim() && (
                                <div className="al-trans">{exampleTrans}</div>
                              )}
                            </div>
                          )}

                          {notesValue && <div className="al-notes">{notesValue}</div>}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </aside>
  )

  if (variant === 'drawer') {
    return (
      <div className="fixed inset-0 z-30 flex justify-end">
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
