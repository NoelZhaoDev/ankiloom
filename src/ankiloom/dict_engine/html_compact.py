from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from ankiloom.db.connection import open_sqlite_sync
from ankiloom.dict_engine.raw_index import RawDictStore

_DATA_URI_RE = re.compile(r"^data:[^,]{1,80},.+$", re.IGNORECASE | re.DOTALL)
_SINGLE_LATIN_WORD_RE = re.compile(r"^[a-z]{3,16}$")
_CLEAN_LATIN_WORD_RE = re.compile(r"^[a-z][a-z' -]{2,18}$")
_CLEAN_CJK_WORD_RE = re.compile(r"^[\u3040-\u30ff\u4e00-\u9fff]{2,10}$")
_NON_ASCII_LANGS = frozenset({"ja", "zh", "ko"})


@dataclass(frozen=True)
class CompactSample:
    headword: str
    resolved_key: str
    original_chars: int
    compacted_html: str
    truncated: bool


def _node_signature(tag: Tag) -> tuple[str, tuple[str, ...]]:
    classes = tag.get("class")
    if isinstance(classes, list):
        norm_cls = tuple(sorted(str(c) for c in classes if str(c).strip()))
    elif isinstance(classes, str) and classes.strip():
        norm_cls = tuple(sorted(classes.split()))
    else:
        norm_cls = ()
    return (tag.name, norm_cls)


def _contains_sound_link(tag: Tag) -> bool:
    for a in tag.find_all(["a", "audio", "source"]):
        for attr in ("href", "src", "data-sound"):
            val = a.get(attr)
            if isinstance(val, str) and val.strip().lower().startswith(("sound://", "mdd://")):
                return True
    return False


def _prune_tree(
    node: Tag,
    *,
    max_similar_siblings: int,
    max_text_len: int,
) -> None:
    # 1. Clean noisy inline attributes and truncate huge text nodes
    for attr in ("src", "href", "style"):
        val = node.get(attr)
        if isinstance(val, str):
            if attr in ("src", "href") and _DATA_URI_RE.match(val.strip()) and len(val) > 64:
                node[attr] = "data:...omitted..."
            elif attr == "style" and len(val) > 120:
                node[attr] = val[:117] + "..."

    # Collapse large inline SVGs while preserving outer tag/class
    if node.name == "svg" and len(str(node)) > 200:
        node.clear()
        node.append(Comment(" svg omitted "))
        return

    # 2. Group direct Tag children by (tag, classes) and fold excessive repeats
    children = list(node.children)
    sig_kept_count: dict[tuple[str, tuple[str, ...]], int] = {}
    sig_has_sound: dict[tuple[str, tuple[str, ...]], bool] = {}
    sig_omitted: dict[tuple[str, tuple[str, ...]], int] = {}
    sig_last_kept: dict[tuple[str, tuple[str, ...]], Tag] = {}

    for child in children:
        if isinstance(child, Comment):
            child.extract()
            continue
        if isinstance(child, NavigableString):
            raw_txt = str(child)
            if len(raw_txt.strip()) > max_text_len:
                compact_txt = " ".join(raw_txt.split())[:max_text_len] + "..."
                child.replace_with(NavigableString(compact_txt))
            continue
        if not isinstance(child, Tag):
            continue
        if child.name in ("script", "style", "noscript"):
            child.decompose()
            continue

        sig = _node_signature(child)
        kept = sig_kept_count.get(sig, 0)
        child_has_sound = _contains_sound_link(child)

        # Keep up to max_similar_siblings, plus at most 1 extra if none kept so far had sound://
        keep_this = kept < max_similar_siblings or (
            child_has_sound and not sig_has_sound.get(sig, False) and kept == max_similar_siblings
        )
        if keep_this:
            sig_kept_count[sig] = kept + 1
            if child_has_sound:
                sig_has_sound[sig] = True
            sig_last_kept[sig] = child
            _prune_tree(
                child,
                max_similar_siblings=max_similar_siblings,
                max_text_len=max_text_len,
            )
        else:
            sig_omitted[sig] = sig_omitted.get(sig, 0) + 1
            child.decompose()

    for sig, omitted_cnt in sig_omitted.items():
        anchor = sig_last_kept.get(sig)
        if anchor is not None and anchor.parent is not None:
            tag_name, classes = sig
            cls_suffix = ("." + ".".join(classes)) if classes else ""
            anchor.insert_after(
                Comment(f" ... {omitted_cnt} similar <{tag_name}{cls_suffix}> siblings omitted ... ")
            )


def _render_compact_pass(
    raw_html: str, *, max_similar_siblings: int, max_text_len: int
) -> str:
    soup = BeautifulSoup(raw_html, "lxml")
    root: Tag = soup.body if soup.body is not None else soup
    _prune_tree(root, max_similar_siblings=max_similar_siblings, max_text_len=max_text_len)
    if soup.body is not None:
        inner = "".join(str(c) for c in soup.body.contents)
    else:
        inner = str(soup)
    # Collapse runs of blank lines while keeping readable structure
    lines = [line.rstrip() for line in inner.splitlines()]
    compact_lines: list[str] = []
    prev_blank = False
    for line in lines:
        is_blank = not line.strip()
        if is_blank and prev_blank:
            continue
        compact_lines.append(line)
        prev_blank = is_blank
    return "\n".join(compact_lines).strip()


def compact_raw_html(
    raw_html: str,
    *,
    max_chars: int = 4500,
    max_similar_siblings: int = 2,
    max_text_len: int = 220,
) -> tuple[str, bool]:
    """Shrink verbose dictionary HTML while preserving 100% of tag/class/sound:// DOM structure.

    Returns (compacted_html, was_hard_truncated).
    """
    if not raw_html.strip():
        return "", False

    rendered = _render_compact_pass(
        raw_html,
        max_similar_siblings=max_similar_siblings,
        max_text_len=max_text_len,
    )
    if len(rendered) <= max_chars:
        return rendered, False

    # Second pass: tighter folding (1 sibling per class signature) before hard truncation
    rendered = _render_compact_pass(
        raw_html,
        max_similar_siblings=1,
        max_text_len=min(120, max_text_len),
    )
    if len(rendered) <= max_chars:
        return rendered, False

    # Safe hard truncation at tag closing boundary
    cut = rendered[:max_chars]
    last_gt = cut.rfind(">")
    if last_gt > max_chars // 2:
        cut = cut[: last_gt + 1]
    cut = cut.rstrip() + (
        f"\n<!-- truncated at {max_chars} chars (original {len(raw_html)} chars); "
        "DOM hierarchy above preserves exact tags/classes/sound:// links -->"
    )
    return cut, True


def pick_representative_headwords(
    sqlite_path: str | Path,
    *,
    count: int = 2,
    lang: str | None = None,
) -> list[str]:
    """Deterministically select compact, representative headwords across the entire SQLite table."""
    target_n = max(1, count)
    norm_lang = (lang or "").strip().lower()

    with open_sqlite_sync(sqlite_path, read_only=True) as conn:
        total_entries = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
        if total_entries == 0:
            return []

        # Stride evenly across the full table so A-Z and Kana/Kanji sections are all represented
        stride = max(1, total_entries // 4000)
        rows = conn.execute(
            """
            SELECT key, LENGTH(html) AS sz,
                   CASE WHEN INSTR(LOWER(html), 'sound://') > 0 THEN 1 ELSE 0 END AS has_audio
            FROM entries
            WHERE (id % ?) = 0 AND LENGTH(html) BETWEEN 150 AND 30000
            ORDER BY id ASC
            LIMIT 5000
            """,
            (stride,),
        ).fetchall()

        if len(rows) < target_n:
            rows = conn.execute(
                """
                SELECT key, LENGTH(html) AS sz,
                       CASE WHEN INSTR(LOWER(html), 'sound://') > 0 THEN 1 ELSE 0 END AS has_audio
                FROM entries
                ORDER BY LENGTH(html) ASC
                LIMIT 200
                """
            ).fetchall()

    if not rows:
        return []

    parsed = [
        (str(r["key"]).strip(), int(r["sz"]), bool(r["has_audio"]))
        for r in rows
        if str(r["key"]).strip()
    ]
    if not parsed:
        return []

    if norm_lang in _NON_ASCII_LANGS:
        preferred = [item for item in parsed if _CLEAN_CJK_WORD_RE.match(item[0])]
    else:
        single_latin = [item for item in parsed if _SINGLE_LATIN_WORD_RE.match(item[0])]
        if len(single_latin) >= target_n:
            preferred = single_latin
        else:
            preferred = [
                item
                for item in parsed
                if _CLEAN_LATIN_WORD_RE.match(item[0]) or _CLEAN_CJK_WORD_RE.match(item[0])
            ]
    pool = preferred if len(preferred) >= target_n else parsed

    audio_pool = [item for item in pool if item[2]]
    active = audio_pool if len(audio_pool) >= target_n else pool

    # Prefer sweet-spot entries (1.5KB–14KB) when enough exist; otherwise use full active pool
    sweet_spot = [item for item in active if 1500 <= item[1] <= 14000]
    ranked = sorted(sweet_spot if len(sweet_spot) >= target_n else active, key=lambda x: x[1])

    picked: list[str] = []
    seen_lower: set[str] = set()

    if target_n == 1:
        percentiles = [0.40]
    elif target_n == 2:
        percentiles = [0.30, 0.72]
    else:
        percentiles = [i / (target_n - 1) for i in range(target_n)]

    for pct in percentiles:
        idx = min(len(ranked) - 1, max(0, int(round((len(ranked) - 1) * pct))))
        before_len = len(picked)
        for delta in range(len(ranked)):
            for cand_idx in (idx + delta, idx - delta):
                if 0 <= cand_idx < len(ranked):
                    hw = ranked[cand_idx][0]
                    if hw.lower() not in seen_lower:
                        seen_lower.add(hw.lower())
                        picked.append(hw)
                        break
            if len(picked) > before_len:
                break
        if len(picked) >= target_n:
            break

    return picked[:target_n]


def collect_compact_samples(
    sqlite_path: str | Path,
    *,
    dict_id: str,
    words: list[str] | None = None,
    lang: str | None = None,
    count: int = 2,
    max_chars_per_sample: int = 4500,
) -> list[CompactSample]:
    """Lookup requested or auto-picked headwords and return DOM-compacted raw HTML samples."""
    store = RawDictStore(sqlite_path, dict_id=dict_id)
    chosen_words = (
        [w.strip() for w in words if w.strip()]
        if words
        else pick_representative_headwords(sqlite_path, count=count, lang=lang)
    )
    samples: list[CompactSample] = []
    for hw in chosen_words:
        res = store.lookup_sync(hw)
        if not res.html or not res.resolved_key:
            continue
        compacted, truncated = compact_raw_html(res.html, max_chars=max_chars_per_sample)
        samples.append(
            CompactSample(
                headword=hw,
                resolved_key=res.resolved_key,
                original_chars=len(res.html),
                compacted_html=compacted,
                truncated=truncated,
            )
        )
    return samples


def build_ai_brief_prompt(
    *,
    dict_id: str,
    label: str,
    lang: str,
    role: str,
    raw_sqlite_path: str,
    entry_count: int,
    link_count: int,
    media_count: int,
    media_extensions: dict[str, int],
    samples: list[CompactSample],
) -> str:
    """Build a self-contained, chat-UI-friendly prompt with 1-shot example & strict YAML template."""
    ext_summary = (
        ", ".join(f"{k}:{v}" for k, v in list(media_extensions.items())[:8])
        if media_extensions
        else "(none)"
    )
    sample_words_cli = " ".join(f'"{s.headword}"' for s in samples) or '"apple" "record"'

    sample_blocks: list[str] = []
    for idx, s in enumerate(samples, start=1):
        note = (
            f"原始 {s.original_chars} 字符 → 瘦身后 {len(s.compacted_html)} 字符"
            + ("（已安全截断，DOM 树完整）" if s.truncated else "（仅折叠重复兄弟节点，结构无损）")
        )
        sample_blocks.append(
            f"#### 样本 {idx}：词头 `{s.headword}`（resolved_key=`{s.resolved_key}`，{note}）\n"
            f"```html\n{s.compacted_html}\n```"
        )
    samples_md = "\n\n".join(sample_blocks)

    fallback_comment = (
        '\n        fallback_when:\n          - "examples_empty"\n          - "definition_empty"'
        if role == "fallback"
        else ""
    )

    return f"""你正在帮我为开源本地 Anki 制卡工具 **AnkiLoom** 编写一本离线词典的 `config.local.yaml` 解析配置。
请严格按照下面的**引擎规则、1-Shot 范例和输出模板**生成可直接粘贴使用的 YAML。

---

## 1. 解析引擎硬约束（必须 100% 遵守）

1. **解析引擎**：Python `BeautifulSoup4`（`lxml`）+ `SoupSieve`。
   - 支持 `:scope > ...`、`:not(...)`、逗号并列多选择器。
   - **不支持** CSS 伪元素（`::before` / `::after`）；若音标斜杠 `/` 等符号由 CSS 伪元素渲染、原始 HTML 文本里没有，请用 `field_transforms.ipa.regex_rules` 补全。
2. **仅允许使用以下 11 个 `selectors` 键**（按词典实际包含的内容选用，**严禁自创键名**）：
   - **发音作用域**：
     - `entry_head`（可选分块根，防止多词性/同形词头跨块错配）
     - `ipa`（在 `entry_head` 内提取**真实音标/假名读音**，切勿误选词头拼写或音节划分如 `hyphenation`）
     - `word_audio`（在 `entry_head` 内提取 `href`/`src` 以 `sound://` 开头的单词音频；注意用 `:scope >` 或精确类名/路径前缀避免误抓例句音频）
   - **义项作用域**：
     - `sense_block`（可选义项分块根；配置后同块内的义项与例句会自动联动筛选）
     - `pos`（**释义型词典必填**：提取词性标签，如 `noun`/`verb`/`名`；可位于 `entry_head` 或 `sense_block` 内，引擎会自动将词性绑定至独立 `pos` 字段并从释义文本中剥离已命中的内联 `pos` 节点；纯发音词典可省略）
     - `definition`（在 `sense_block` 内提取主释义）
     - `definition_translation`（可选：双解词典中文释义，与 `definition` 自动拼为 `中文 — 英文`）
     - `example_block`（在 `sense_block` 内提取单条例句容器）
     - `example_text`（可选：在 `example_block` 内提取例句原文；省略则自动取剔除音频与译文后的文本）
     - `example_translation`（可选：在 `example_block` 内提取例句译文）
     - `example_audio`（可选：在 `example_block` 内提取例句 `sound://` 音频）
3. **可选声明式 `field_transforms` 原语**（可作用于 `ipa` / `word_audio` / `pos` / `definition` / `definition_translation` / `example_text` / `example_translation`，仅允许以下 5 个键）：
   - `multi_match`: `"split"`（默认）或 `"join"`（将同一作用域多个匹配节点合并为一个值，如日语假名+音调或复合词性）
   - `join_with`: 字符串（默认 `" "`）
   - `inherit_previous`: `true` | `false`（仅 `ipa`：后续 `entry_head` 有音频但未重复标音标时沿用上一个有效音标）
   - `exclude_selectors`: `["..."]`（在提取该字段前按 CSS 选择器剥离噪音子节点，如角标、词性冗余块或弹窗按钮）
   - `regex_rules`: `[{{pattern: "...", replace: "..."}}]`（Python `re.sub` 语法，注意 YAML 双引号内反斜杠需双写如 `"\\\\1"`）
4. **结构极乱时的兜底**：若下方原始 HTML 完全没有稳定的标签/类名结构（全是裸 `<br>`/`<font>`），请明确建议改用 `tier: "L3_LLM"` 与 `trigger_mode: "fallback"` 并设置 `regex_preserve_audio: "sound://[^\\"'\\\\s]+"`。

---

## 2. 1-Shot 输入 → 输出范例（请严格对齐此风格与缩进）

### 范例输入 HTML：
```html
<div class="entry">
  <span class="entryhead">
    <span class="pos">noun</span>
    <span class="pron">/ˈrek.ɔːd/</span>
    <a class="spk" href="sound://hwd/record_uk.mp3">UK</a>
    <a class="spk" href="sound://hwd/record_us.mp3">US</a>
  </span>
  <span class="sense">
    <span class="def">a written account of something</span>
    <span class="defcn">记录；记载</span>
    <span class="example">
      <a class="exa" href="sound://exa/ex1.mp3">Play</a>
      <span class="ex-en">Keep a record of your expenses.</span>
      <span class="ex-zh">记下你的开销。</span>
    </span>
  </span>
</div>
```

### 范例输出 YAML：
```yaml
dictionaries:
  en:
    sources:
      - id: "demo_en"
        label: "示例双解词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/demo_en.sqlite"
        selectors:
          entry_head: "span.entryhead"
          ipa: "span.pron"
          word_audio: ":scope > a.spk[href^='sound://']"
          sense_block: "span.sense"
          pos: "span.entryhead > span.pos"
          definition: "span.def"
          definition_translation: "span.defcn"
          example_block: "span.example"
          example_text: "span.ex-en"
          example_translation: "span.ex-zh"
          example_audio: "a.exa[href^='sound://']"
        field_transforms:
          ipa:
            inherit_previous: true
    # 注意：field_priority 与 sources 同级（属于 dictionaries.<lang>），切勿缩进到单个 source 内部
    field_priority:
      ipa: ["demo_en"]
      word_audio: ["demo_en"]
      definition: ["demo_en"]
      examples: ["demo_en"]
```

---

## 3. 你必须严格遵循的输出模板

请只输出：
1. **一段完整的 YAML 代码块**（按下方模板填写，如果某字段在词典里确实不存在就直接省略对应选择器键，不需要 `field_transforms` 时可省略整个 `field_transforms` 块；若 `config.local.yaml` 中已存在同语种 `sources:`，用户只需合并其中的 `- id: ...` 条目并在同级 `field_priority` 中追加 `"{dict_id}"`）；
2. **简短说明（3–5 条以内）**：解释关键选择器选择依据与可能的注意事项（如是否需要 `assets_dir` 放配套 CSS）。

```yaml
dictionaries:
  {lang}:
    sources:
      - id: "{dict_id}"
        label: "{label}"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "{role}"{fallback_comment}
        raw_sqlite_path: "{raw_sqlite_path}"
        selectors:
          # 按真实 HTML 填写命中的选择器（词典确实不存在的字段直接删除该行）
          entry_head: "..."
          ipa: "..."
          word_audio: "..."
          sense_block: "..."
          pos: "..."                    # 释义型词典必填（纯发音词典可删除）
          definition: "..."
          definition_translation: "..." # 双解词典填写，单语词典删除
          example_block: "..."
          example_text: "..."
          example_translation: "..."    # 双解词典填写，单语词典删除
          example_audio: "..."
        # 如需要再保留 field_transforms，不需要则整段删除
        field_transforms:
          ipa:
            inherit_previous: true
    # field_priority 与 sources 同级，切勿放进 - id 块内
    field_priority:
      ipa: ["{dict_id}"]
      word_audio: ["{dict_id}"]
      definition: ["{dict_id}"]
      examples: ["{dict_id}"]
```

---

## 4. 待适配词典的真实元信息与精简 HTML 样本

- **词典 ID**：`{dict_id}`（显示名：`{label}`，目标语种：`{lang}`，预期角色：`{role}`）
- **SQLite 路径**：`{raw_sqlite_path}`
- **索引统计**：`entries={entry_count}`，`links={link_count}`，`media={media_count}`
- **媒体扩展名分布**：`{ext_summary}`

{samples_md}

---

## 5. 输出前请你先自检

1. 每个选择器里的标签名与 `class` 是否都**真实出现**在上方 HTML 样本中？（严禁凭记忆猜词典类名）
2. 是否已正确填写 `pos`？（除纯发音词典外，释义型词典必须填写 `pos`，且应精准命中简短词性标签而非整段释义）
3. `ipa` 是否命中真实音标/读音标签，而**没有**误选词头拼写或音节划分（如 `hyphenation`/`hwd`）？若文本音标首尾缺 `/`，请加 `field_transforms.ipa.regex_rules`。
4. `word_audio` 会不会误命中例句里的 `sound://` 链接？若会，请加 `:scope >` 或更具体的 `href^='sound://...'` 前缀或类名区分。
5. `field_priority` 是否与 `sources:` 保持同级缩进（没有误缩进到 `- id:` 内部）？
6. 生成后我会在本地运行下方命令验收，如有任何选择器的 `never_matched` 或文本错位，我会把 JSON 诊断结果贴回给你修正：
   ```bash
   uv run ankiloom check "{dict_id}" {sample_words_cli} --json
   # （等价旧命令：uv run ankiloom test-parse "{dict_id}" {sample_words_cli} --json）
   ```
"""
