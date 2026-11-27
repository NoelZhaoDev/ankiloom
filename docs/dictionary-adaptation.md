# 词典兼容性检测、CSS 选择器与 AI 适配规范接口

AnkiLoom 采用「完全配置驱动、零词典硬编码」架构，你可以挂载任意自有的离线词典，而无需修改任何 Python 源代码。本文档解决最核心的三个问题：

1. **怎么判断我的词典能否被 AnkiLoom 解析？**
2. **如何从纯净原始 HTML 写出准确、健壮的 `L2_CSS` 选择器与 `field_transforms`？**
3. **如何把适配工作交给 AI（ChatGPT / Claude / Cursor / Antigravity），并用确定性 CLI 完成自动验收？**

---

## 一、我的词典能适配吗？（兼容性矩阵与预检）

### 1. 格式与音频兼容性总览

| 类别 | 支持情况 | 说明 |
| :--- | :--- | :--- |
| **MDict `.mdx` / `.mdd`（v1.2 / v2.0）** | ✅ 原生支持 | 内置纯 Python 流式解析器，支持无压缩与 `zlib` 压缩、v2.0 索引头加密（`Encrypted=2`）、多跳及一对多 `@@@LINK=` 跳转、GB 级多卷 `.mdd` 低内存建库 |
| **结构化 JSONL（Kaikki / Wiktionary / Yomitan）** | ✅ 原生支持 | 使用 `uv run ankiloom index dict.jsonl --out ...`，在配置中设 `tier: "L1_JSON"` 即可免写 CSS 选择器 |
| **LZO 压缩旧词典 / DRM 强加密 / MDict v3.0** | ❌ 不直接支持 | `inspect-dict` 会提前标红提示；LZO 压缩词典需先用第三方 MDict 工具转为 `zlib` 压缩再建库 |
| **`.mp3` / `.ogg` / `.wav` / `.m4a` / `.flac` 音频** | ✅ 原生直出 | 流式读取 MDD BLOB，无需解包 `.mdd` |
| **原始 ADTS `.aac` 音频** | ✅ 自动适配 | 宿主机有 `ffmpeg` 时自动转码缓存为 MP3；无 `ffmpeg` 时按原生 `audio/aac` 安全透传 |
| **`.spx`（Ogg/Speex）音频** | ⚠️ 需 `ffmpeg` | 有 `ffmpeg` 时自动转码缓存为 MP3；无 `ffmpeg` 时自动走 `E-MDD-MISS` 降级 TTS |

### 2. 建库前必跑：`inspect-dict` 毫秒级预检

> **终端参数引号规范（重要）**：
> - 凡文件路径、显示名称（`--label`）或词头包含**空格、中文/日文、括号**等字符，在终端执行命令时**务必用英文双引号 `"..."` 包裹**，否则 Shell 会截断参数或报错。
> - `--id`（即 YAML 中的词典 `id`）建议仅使用**纯英文小写字母、数字和下划线**（如 `my_en_dict`），中文友好名称请写在 `--label "我的词典"` 中。
> - 所有导出的临时样本或提示词文件建议统一放在 `./data/` 目录下（已被 `.gitignore` 自动忽略），保持仓库根目录整洁。

**切勿直接对体积上 GB 的词典盲目建库**——很多商业词典的多卷 `.mdd` 会把几 GB 的插图和音频分开放置。先执行预检命令（只读头信息与索引键，瞬间完成）：

```bash
uv run ankiloom inspect-dict "/path/to/your_dict.mdx"
```

典型输出示例：
```text
MDX: /path/to/learner.mdx (48.2 MB)
  Title: My Learner Dictionary | Version: 2.0 | Encoding: UTF-8
  Compression: zlib | Encrypted: 2 | Entries: 120450
  Supported: YES (OK)
  Sample headwords: a, abandon, ability, able, ...
Sibling MDD volumes (2):
  - learner.mdd (1200.5 MB, resources=45000, compression=zlib): .jpg:44800, .png:200
  - learner.1.mdd (310.2 MB, resources=86000, compression=zlib): .mp3:86000
Tip: Non-audio/image-heavy MDD volumes detected (1). Index only audio volumes to keep SQLite small:
  uv run ankiloom index "/path/to/learner.mdx" --out "./data/dicts/learner.sqlite" --mdd "/path/to/learner.1.mdd"
```

根据预检结果执行建库：
```bash
# 常规单卷或全部挂载
uv run ankiloom index "/path/to/your_dict.mdx" --out "./data/dicts/my_dict.sqlite"

# 多卷 .mdd 时仅挂载音频卷（强烈推荐，可把 SQLite 体积缩减 70%+）
uv run ankiloom index "/path/to/your_dict.mdx" --out "./data/dicts/my_dict.sqlite" --mdd "/path/to/audio_only.mdd"

# 纯文本词典或暂不需要词典原声（极速建库）
uv run ankiloom index "/path/to/your_dict.mdx" --out "./data/dicts/my_dict.sqlite" --no-mdd
```

---

## 二、解析层级（`tier`）与触发模式（`trigger_mode`）决策树

```mermaid
flowchart TD
    S["已通过 ankiloom index 建成 Raw SQLite"] --> Q1{"词典源是否为 JSONL<br/>(Kaikki / Yomitan)?"}
    Q1 -->|是| L1["tier: L1_JSON<br/>零选择器直接解析"]
    Q1 -->|否：MDict HTML| Q2{"导出 dump-raw HTML 后<br/>DOM 结构是否带清晰 class / 标签?"}
    Q2 -->|是（绝大多数现代词典）| L2["tier: L2_CSS（推荐主力）<br/>毫秒级、零 Token、100% 确定性"]
    Q2 -->|否（纯 br/font 杂乱旧排版）| L3["tier: L3_LLM<br/>正则锁死 sound:// 白名单 + LLM 抽取"]
```

搭配三种 `trigger_mode` 实现最佳速度与丰富度平衡：
- **`always`**：主力综合词典（1–2 本即可），并行快路径自动聚合。
- **`fallback`**：补漏词典（特别适合 `L3_LLM` 旧词典），通过 `fallback_when` 指定空缺条件（`ipa_empty` / `word_audio_empty` / `definition_empty` / `examples_empty`），仅在主力词典缺项时才触发。
- **`on_demand`**：专项补充词典（如纯发音词典、词源词典、同义词辨析词典）。平时不拖慢速度也不污染候选池，审卡时可按**「音 / 释 / 例」**三个模块一键按需注入，再次点击可持久化撤回。

---

## 三、`L2_CSS` 选择器与 `field_transforms` 精确技术契约

> **铁律：严禁根据 GoldenDict / 欧路词典 / MDict GUI 渲染后的 DOM 写选择器！**
> 第三方词典软件会注入自定义节点、重写 `sound://` 链接或执行词典内置 JS 改动 DOM 结构。**唯一可信的输入**是通过 `ankiloom ai-brief` 或 `ankiloom dump-raw --compact` 从 Raw SQLite 导出的纯净原始 HTML：
> ```bash
> # 导出指定词的瘦身版原始 HTML（自动折叠重复兄弟节点，保留 100% 标签/类名/sound:// 结构）
> uv run ankiloom dump-raw "./data/dicts/my_dict.sqlite" "record" --compact --out "./data/tmp/record_compact.html"
> ```

### 1. 全部 10 个受支持的 `selectors` 键及其作用域

AnkiLoom 使用 Python **`BeautifulSoup4` (`lxml`) + `SoupSieve`** 执行 CSS 选择器，严格分为**发音作用域**与**义项作用域**两棵子树：

#### A. 发音作用域（Pronunciations）
| 选择器键 | 所属作用域 | 作用与行为细节 |
| :--- | :--- | :--- |
| `entry_head` | 整条 HTML 根（可选） | 按词条头/同形词头分块作用域。配置后会在每个 `entry_head` 内独立配对 `ipa` 与 `word_audio`，避免多词性/同形词（如 `record` n. / v.）跨块错配；不配则以整篇 HTML 为单作用域 |
| `ipa` | `entry_head`（或根） | 提取音标/读音文本（使用 `get_text("", strip=False)` 再折叠空白，绝不拆碎 `ˈæp<i>ə</i>l` 这类行内标签） |
| `word_audio` | `entry_head`（或根） | 提取发音链接节点的 `href` / `src`（须以 `sound://` 或 `mdd://` 开头）。若音频路径包含 `bre`/`gb`/`uk` 或 `ame`/`us` 片段会自动标记英/美音标牌。当作用域内 `ipa` 数量等于 `word_audio` 数量时自动 **1 对 1 按位置配对**；否则首条 IPA 配给全部音频，其余 IPA 作为纯文本候选项保留 |

#### B. 义项与例句作用域（Senses / Definitions / Examples）
| 选择器键 | 所属作用域 | 作用与行为细节 |
| :--- | :--- | :--- |
| `sense_block` | 整条 HTML 根（可选） | 按义项分块；不配则以整篇 HTML 为单作用域 |
| `definition` | `sense_block`（或根） | 主释义文本节点 |
| `definition_translation` | `sense_block`（或根） | 可选：双解词典的中文释义节点；与 `definition` 同位置配对后自动拼为 **`中文译文 — 原文释义`** |
| `example_block` | `sense_block`（或根） | 单条例句容器节点（未配置时不会提取例句） |
| `example_text` | `example_block`（可选） | 例句原文子节点；若省略，系统自动取 `example_block` 剔除 `example_audio` 与 `example_translation` 后的纯文本 |
| `example_translation` | `example_block`（可选） | 例句中文译文子节点 |
| `example_audio` | `example_block`（可选） | 例句发音节点（提取 `href` / `src` / `data-sound` 中的 `sound://` 链接） |

### 2. SoupSieve 选择器编写要点
- **支持 `:scope > ...`**：当 `entry_head` 或 `sense_block` 下存在嵌套子块、只想选直接子元素（防止把例句音频误收成词头音频）时，用 `:scope > a[href^='sound://']`。
- **支持 `:not(...)` 与逗号并列多选择器**：例如 `:scope > meaning:not(.C)`、`span.kana, span.pitch`。
- **不支持 CSS 伪元素（`::before` / `::after`）**：某些词典的音标斜杠 `/` 或括弧是用 CSS `::before { content: "/"; }` 画出来的，DOM 文本本身不含 `/`，请使用下文的 `field_transforms.regex_rules` 声明式补全。

### 3. 声明式 `field_transforms` 原语（零代码清洗）

支持在 `ipa`、`definition`、`example_text`、`example_translation` 四个字段上配置以下通用变换原语：

| 字段 | 类型 | 默认值 | 作用 |
| :--- | :--- | :--- | :--- |
| `multi_match` | `"split" \| "join"` | `"split"` | 同一作用域命中多个节点时的策略：`split` 生成多条候选；`join` 拼接为单条（例如把日语假名与音调节点合并为一个读音） |
| `join_with` | `string` | `" "` | `multi_match: "join"` 时的连接符 |
| `inherit_previous` | `bool` | `false` | 仅对 `ipa` 生效：当后续 `entry_head` 子块有音频但未重复标注音标时，自动沿用上一个有效音标 |
| `regex_rules` | `list[{pattern, replace}]` | `[]` | 按顺序执行 Python `re.sub(pattern, replace, text)`；加载配置时会预编译校验，非法正则直接报 `422 E-CFG-SCHEMA` |

### 4. 逃生舱配套样式（可选）
在词典配置中加上 `assets_dir: "./path/to/dict_folder"`，右栏「原词典排版」逃生舱会自动在隔离沙箱（`sandbox="allow-scripts"`）内加载该目录下的 `.css` / `.js` 与图片（也可通过 `css_files` / `js_files` 精确指定），并安全桥接 `sound://` 点击试听。

---

## 四、让 AI 帮你生成词典配置（双路线标准接口）

真实商业词典的常见大词（如 `apple`、`record`）原始 HTML 动辄 50–150 KB，**千万不要直接把未瘦身的整篇 HTML 粘贴进网页对话框**。根据你使用的 AI 形态，请选择下面两条路线之一：

---

### 路线 A：普通网页对话框用户（ChatGPT / DeepSeek / Claude / Kimi — 最省心）

你不需要自己猜哪几个词短、也不需要手工拼接 Prompt。直接运行一条 **`ai-brief`** 命令：

```bash
uv run ankiloom ai-brief "./data/dicts/my_dict.sqlite" \
  --id my_dict \
  --label "我的词典" \
  --lang en \
  --role always
```

> 如需指定特定词头而非自动抽样，可追加 `--word "apple" --word "record"`；`--role` 可选 `always`（主力）/ `on_demand`（按需补充）/ `fallback`（兜底）。

**这条命令会自动替你做 4 件事**，生成约 **10–14 KB** 的 `./data/ai_brief_my_dict.txt`（落在 `data/` 下自动被 `.gitignore` 保护，绝不污染仓库根目录）：
1. **自动挑选 2 个精简代表词**：直接分析 SQLite 中 `LENGTH(html)` 与 `sound://` 分布，避开几十 KB 的超级多义词和空壳词，跨英/日/发音词典通用；
2. **保结构 DOM 瘦身**：自动剔除 `<script>`/`<style>`/base64 图片，并将同一父节点下重复 2 次以上的同类兄弟节点折叠（例如 15 个义项只保留前 2 个并标注省略数），**100% 保留标签名、`class`、`id`、`href="sound://..."` 属性**；
3. **自动注入完整规则 + 1-Shot 输入输出范例 + 严格 YAML 输出结构模板**；
4. **预填好本地验收命令**。

**接下来只需 3 步闭环**：
1. 打开 `./data/ai_brief_my_dict.txt`，**全选复制**（或直接作为文本附件上传）发送给任意网页 AI；
2. 将 AI 返回的 YAML 片段粘贴进 `config.local.yaml`（或在网页端右上角「设置 → 高级 YAML」粘贴并点击**保存并热重载**）；
3. 运行命令终端提示的那条验收命令：
   ```bash
   uv run ankiloom test-parse "my_dict" "<样本词1>" "<样本词2>" --json
   ```
   检查输出中的 `pronunciations`、`definitions`、`examples` 是否干净、`mdd_exists` 是否为 `true`、`diagnostics` 是否为空列表 `[]`。如果有任何报错或漏提，把这段极短的 JSON 直接贴回同一个对话框，AI 通常 1 轮即可修正！

---

### 路线 B：AI Coding Agent 用户（Claude Code / Cursor / Antigravity）

如果你使用具备终端执行能力的 AI Agent，直接把下面这段指令发给它即可全自动闭环：

````markdown
请帮我把本地词典 SQLite 索引 `./data/dicts/<my_dict>.sqlite` 接入 AnkiLoom 的 `config.local.yaml`（目标语种：`en`，词典 ID：`my_dict`，显示名：`我的词典`，角色：`always`）。

请按以下标准流程自主完成并验证：
1. 先运行 `uv run ankiloom ai-brief "./data/dicts/<my_dict>.sqlite" --id my_dict --label "我的词典" --lang en --role always`（或在需要查看特定词时运行 `uv run ankiloom dump-raw "./data/dicts/<my_dict>.sqlite" "<word>" --compact`）读取引擎规则、1-Shot 范例、输出模板与瘦身后的纯净 HTML 样本。
2. 严禁修改业务代码，严禁使用第三方词典软件渲染后的 DOM，只允许使用规范中的 10 个 `selectors` 键与 4 个 `field_transforms` 原语编写 `config.local.yaml` 中的 `dictionaries.<lang>.sources` 和 `field_priority`。
3. 写入配置后，运行 `uv run ankiloom test-parse "my_dict" "<测试词1>" "<测试词2>" --json` 验收，必须满足：
   - 所有测试词 `found == true`；
   - `diagnostics` 为空且核心选择器无意外 `selector_hits == 0`；
   - 音标、释义、例句干净无串位；若含音频 MDD 则 `mdd_exists == true`。
4. 如未通过，根据 JSON 诊断与瘦身 HTML 迭代修正，直至全部通过后再向我汇报。
````

---

## 五、4 类典型场景匿名化配置范例

以下范例均经过 `AppConfig` Schema 校验，抽象自真实多语种词典的常见 DOM 模式，可直接按需套用修改。

### 范例 A：双解学习型英语词典（多词性同形词头 + 避免误抓例句音频）
痛点：同一单词有多个词性块，第二块有音频但未重复写音标；词头和例句都用 `<a>` 放音频。
```yaml
dictionaries:
  en:
    example_sort_mode: "by_priority"
    sources:
      - id: "en_learner_main"
        label: "双解学习词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/en_learner_main.sqlite"
        assets_dir: "./my_dicts/en_learner_main"   # 可选：逃生舱自动加载同目录 .css/.js
        selectors:
          entry_head: "span.entryhead"
          ipa: "span.proncodes"
          word_audio: ":scope > a[href^='sound://hwd/']"  # 仅抓直接子级词头音
          sense_block: "span.sense"
          definition: "span.def"
          definition_translation: "span.defcn"            # 自动拼为「中文 — 英文」
          example_block: "span.example"
          example_text: "span.ex-en"
          example_translation: "span.ex-zh"
          example_audio: "a[href^='sound://exa/']"
        field_transforms:
          ipa:
            inherit_previous: true                        # 后续词性子块沿用前一个有效音标
    field_priority:
      ipa: ["en_learner_main"]
      word_audio: ["en_learner_main"]
      definition: ["en_learner_main"]
      examples: ["en_learner_main"]
```

### 范例 B：专项发音词典（`on_demand` 按需补充 + 补全伪元素斜杠 `/`）
痛点：词典只含音标与英/美音频，且 `/` 是通过 CSS `::before` / `::after` 渲染的，原始 HTML 文本没有斜杠。
```yaml
dictionaries:
  en:
    sources:
      - id: "en_pron_guide"
        label: "专项发音词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "on_demand"                         # 平时不跑，审卡时按需点「音」注入
        raw_sqlite_path: "./data/dicts/en_pron_guide.sqlite"
        selectors:
          entry_head: "span.pron-block"
          ipa: "span.pron-body > span.ipa-group"
          word_audio: "span.audio-bar a[href^='sound://']"
        field_transforms:
          ipa:
            inherit_previous: true
            regex_rules:
              - pattern: "^(?!/)(.+?)(?<!/)$"
                replace: "/\\1/"                          # 自动补全首尾斜杠
```

### 范例 C：日语词典（多选择器拼接读音与音调 + 一对多 `@@@LINK=`）
痛点：日语词典常把假名音调和汉字表记拆在两个同级标签里，且查假名时会通过 `@@@LINK=` 指向多个同音汉字词条（AnkiLoom 的 Raw SQLite 已自动展开合并全部跳转目标，默认上限 20 条）。
```yaml
dictionaries:
  ja:
    sources:
      - id: "ja_monolingual"
        label: "日语国语辞典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/ja_monolingual.sqlite"
        selectors:
          entry_head: "span.head-group"
          ipa: "span.accent-kana, span.kanji-head"        # 同时命中假名音调与表记
          word_audio: "a[href^='sound://']"
          sense_block: "div.sense-group"
          definition: ":scope > p.meaning:not(.ref-note)" # 过滤非正文交叉引用
          example_block: ":scope > p.meaning:not(.ref-note) > span.example"
        field_transforms:
          ipa:
            multi_match: "join"                           # 将同一词条头下的多个读音标签合并为一个
            join_with: " "
            inherit_previous: true
    field_priority:
      ipa: ["ja_monolingual"]
      word_audio: ["ja_monolingual"]
      definition: ["ja_monolingual"]
      examples: ["ja_monolingual"]
```

### 范例 D：无结构老旧词典（`L3_LLM` 条件补漏 + 防音频幻觉）
痛点：HTML 全是 `<br>` 与 `<font>`，无法写可靠 CSS 选择器，但词典例句很丰富。
```yaml
dictionaries:
  en:
    sources:
      - id: "en_legacy_fallback"
        label: "旧版补充词典"
        enabled: true
        tier: "L3_LLM"
        trigger_mode: "fallback"
        fallback_when:
          - "examples_empty"
          - "definition_empty"
        raw_sqlite_path: "./data/dicts/en_legacy_fallback.sqlite"
        regex_preserve_audio: "sound://[^\"'\\s]+"        # 正则锁死允许音频白名单，拦截模型幻觉
```
