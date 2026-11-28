function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
}

function stripHtmlTags(html: string): string {
  return html.replace(/<[^>]+>/g, '')
}

function isTruthyField(value: string | undefined): boolean {
  if (!value) return false
  return value.trim().length > 0
}

function resolveFieldToken(rawToken: string, fields: Record<string, string>): string {
  const token = rawToken.trim()
  if (!token) return ''

  // Support Anki field filter prefixes such as {{text:Word}} or {{furigana:Reading}}
  const colonIdx = token.lastIndexOf(':')
  if (colonIdx > 0) {
    const filter = token.slice(0, colonIdx).trim().toLowerCase()
    const fieldName = token.slice(colonIdx + 1).trim()
    const rawVal = fields[fieldName] ?? ''
    if (filter === 'text') {
      return escapeHtml(stripHtmlTags(rawVal))
    }
    return rawVal
  }

  return fields[token] ?? ''
}

function expandSections(template: string, fields: Record<string, string>): string {
  let current = template
  // Iteratively expand innermost {{#Field}}...{{/Field}} and {{^Field}}...{{/Field}} blocks
  const sectionRe = /\{\{([#^])\s*([^{}]+?)\s*\}\}([\s\S]*?)\{\{\/\s*\2\s*\}\}/g
  for (let pass = 0; pass < 8; pass += 1) {
    let changed = false
    current = current.replace(sectionRe, (_match, kind: string, rawKey: string, inner: string) => {
      changed = true
      const fieldName = rawKey.includes(':') ? rawKey.slice(rawKey.lastIndexOf(':') + 1).trim() : rawKey.trim()
      const truthy = isTruthyField(fields[fieldName])
      if (kind === '#') {
        return truthy ? inner : ''
      }
      return truthy ? '' : inner
    })
    if (!changed) break
  }
  return current
}

function replaceVariables(template: string, fields: Record<string, string>): string {
  return template.replace(/\{\{\s*([^{}#/!^]+?)\s*\}\}/g, (_match, rawToken: string) => {
    const token = rawToken.trim()
    if (token === 'FrontSide') return '{{FrontSide}}'
    return resolveFieldToken(token, fields)
  })
}

function convertSoundTagsToButtons(html: string): string {
  return html.replace(/\[sound:([^\]]+)\]/g, (_match, rawUri: string) => {
    const safeUri = escapeHtml(rawUri.trim())
    return `<button type="button" class="ankiloom-sound-btn" data-sound-uri="${safeUri}" title="试听音频">🔊 试听</button>`
  })
}

export function renderAnkiMustache(
  frontTemplate: string,
  backTemplate: string,
  fields: Record<string, string>,
): { frontHtml: string; backHtml: string } {
  const frontExpanded = replaceVariables(expandSections(frontTemplate, fields), fields)
  const backWithFront = backTemplate.replace(/\{\{\s*FrontSide\s*\}\}/g, frontExpanded)
  const backExpanded = replaceVariables(expandSections(backWithFront, fields), fields)
  return {
    frontHtml: convertSoundTagsToButtons(frontExpanded),
    backHtml: convertSoundTagsToButtons(backExpanded),
  }
}

export function buildAnkiPreviewIframeDoc(
  cardHtml: string,
  cardCss: string,
  nightMode: boolean,
  side?: 'front' | 'back',
): string {
  const modeClass = nightMode ? 'nightMode' : ''
  const defaultBodyBg = nightMode ? '#1c1917' : '#fafaf9'
  const defaultText = nightMode ? '#e7e5e4' : '#1c1917'
  const sideJson = JSON.stringify(side ?? null)
  return `<!doctype html>
<html class="${modeClass}">
<head>
<meta charset="utf-8" />
<style>
  html, body {
    margin: 0;
    padding: 0;
    height: auto;
    background: ${defaultBodyBg};
    color: ${defaultText};
  }
  .ankiloom-sound-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 9999px;
    border: 1px solid ${nightMode ? '#57534e' : '#d6d3d1'};
    background: ${nightMode ? '#292524' : '#ffffff'};
    color: ${nightMode ? '#e7e5e4' : '#44403c'};
    font-size: 11px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    cursor: pointer;
    vertical-align: middle;
  }
  .ankiloom-sound-btn:hover {
    background: ${nightMode ? '#44403c' : '#f5f5f4'};
  }
  ${cardCss}
</style>
</head>
<body class="${modeClass}">
  <div class="card ${modeClass}">${cardHtml}</div>
  <script>
    document.addEventListener('click', function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-sound-uri]') : null;
      if (!btn) return;
      ev.preventDefault();
      var uri = btn.getAttribute('data-sound-uri');
      if (uri) {
        window.parent.postMessage({ type: 'ankiloom:play-preview-sound', uri: uri }, '*');
      }
    });
    (function () {
      var side = ${sideJson};
      if (!side) return;
      function reportHeight() {
        var card = document.querySelector('.card');
        var rawH = card ? card.getBoundingClientRect().height : document.body.scrollHeight;
        var height = Math.ceil(rawH);
        if (height > 0) {
          window.parent.postMessage({ type: 'ankiloom:preview-height', side: side, height: height }, '*');
        }
      }
      if (typeof ResizeObserver !== 'undefined') {
        var card = document.querySelector('.card');
        if (card) {
          new ResizeObserver(reportHeight).observe(card);
        }
      }
      window.addEventListener('load', reportHeight);
      reportHeight();
    })();
  </script>
</body>
</html>`
}
