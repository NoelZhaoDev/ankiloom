# 词典兼容性检测、CSS 选择器与 AI 适配指南

AnkiLoom 采用「完全配置驱动、零词典硬编码」架构，可挂载任意自有离线词典而无需改动代码。本文档包含：
1. 格式与音频兼容性矩阵
2. `L2_CSS` 选择器与 `field_transforms` 技术契约
3. 交给 AI 自动适配 + 确定性 CLI 验收的标准闭环（支持网页 AI 与 Coding Agent）

---

## 一、格式与音频兼容性

| 类别 | 支持情况 | 说明 |
| :--- | :--- | :--- |
| **MDict `.mdx` / `.mdd`（v1.2 / v2.0）** | ✅ 原生支持 | 内置纯 Python 流式解析器，支持无压缩/`zlib` 压缩、v2.0 索引头加密（`Encrypted=2`）、多跳与一对多 `@@@LINK=`、GB 级多卷 `.mdd` 低内存建库 |
| **标准 JSONL（`ankiloom_jsonl_v1`）** | ✅ 原生支持 | 遵循 [JSONL_SCHEMA.md](JSONL_SCHEMA.md) 严格契约，支持 `aliases` 别名索引与内置逃生舱排版，`dict import-jsonl` / `setup` 自动挂载为 `tier: "L1_JSON"` |
| **LZO 压缩 / DRM 强加密 / MDict v3.0** | ❌ 不支持 | `setup` / `inspect-dict` 会自动提示跳过；LZO 词典需先用第三方 MDict 工具转为 `zlib` 压缩 |
| **`.mp3` / `.ogg` / `.wav` / `.m4a` / `.flac`** | ✅ 原生直出 | 流式读取 MDD BLOB，无需解包 `.mdd` |
| **原始 ADTS `.aac`** | ✅ 自动适配 | 有 `ffmpeg` 自动转码缓存 MP3；无 `ffmpeg` 按原生 `audio/aac` 安全透传 |
| **`.spx`（Ogg/Speex）** | ⚠️ 需 `ffmpeg` | 有 `ffmpeg` 转码缓存 MP3；无 `ffmpeg` 自动降级 TTS（`E-MDD-MISS`） |

### 建库与挂载（一条命令搞定）
```bash
uv run ankiloom setup "./MyDicts"
```
`setup` 会自动扫描目录、按 `en/`/`ja/` 语种子目录归类、智能跳过纯图片大卷 MDD、构建 `./data/dicts/<id>.sqlite`、挂载到 `config.local.yaml` 并为新挂载的 `.mdx` 生成 AI 提示词包。如需手工微调分卷，可使用高级命令 `inspect-dict` 与 `index`（详见 [CLI 命令参考](cli.md)）。

---

## 二、解析层级（`tier`）与调度模式

- **`L1_JSON`**：符合 [标准 JSONL 契约](JSONL_SCHEMA.md) 的结构化词典，入库强校验、免写选择器，右栏逃生舱自动渲染语义化 HTML 排版。
- **`L2_CSS`（主力推荐）**：毫秒级、零 Token、100% 确定性 CSS 选择器解析。
- **`L3_LLM`（杂乱旧排版兜底）**：正则预抽取 `sound://` 音频白名单防幻觉 + LLM 抽取并永久缓存。

调度模式可在词典级（`trigger_mode`）或模块级（`module_modes: { ipa, word_audio, definition, examples }`）独立设置：
- **`always`**：主力词典，并行快路径自动聚合。
- **`fallback`**：补漏词典，配合 `fallback_when`（`ipa_empty` / `word_audio_empty` / `definition_empty` / `examples_empty`）按空缺条件触发。
- **`on_demand`**：专项补充词典（如发音、词源），审卡时按「音 / 释 / 例」独立点击补充，再次点击可持久化撤回。
- **`off`**（仅 `module_modes`）：关闭该词典的某个模块。

### 词典核心配置项与易混概念精确对比表

| 配置项 | 所属层级 | 作用与易混项区分 |
| :--- | :--- | :--- |
| `id` | `sources[]` 单本词典 | 纯 ASCII 短标识（如 `"en_learner"`），用于 `field_priority` 引用与 CLI 命令定位，组内不可重复 |
| `label` | `sources[]` 单本词典 | 网页端彩色来源徽标上展示的友好名称（支持中文/日文，不影响索引或缓存） |
| `tier` | `sources[]` 单本词典 | 解析引擎层级：`L1_JSON`（JSONL 免写选择器）\| `L2_CSS`（MDX 确定性选择器）\| `L3_LLM`（杂乱旧 HTML 兜底） |
| `trigger_mode` vs `module_modes` | `sources[]` 单本词典 | `trigger_mode` 是词典级默认开关（`always`/`fallback`/`on_demand`）；`module_modes` 可针对 `ipa`/`word_audio`/`definition`/`examples` 单独覆盖（支持额外值 `"off"`），例如只用某词典的音标和发音、关闭它的释义和例句 |
| `fallback_when` | `sources[]` 单本词典 | 仅 `fallback` 模式生效，指定哪项候选为空时触发补漏（如 `["examples_empty", "definition_empty"]`） |
| `selectors` | `sources[]` 单本词典 | `L2_CSS` 用来定位 DOM 元素的 CSS 选择器集合（仅允许下节列出的 11 个键） |
| `field_transforms` | `sources[]` 单本词典 | **与 `field_priority` 的区别**：用于**清洗/拼接单本词典提取出的文本**（如补全伪元素斜杠 `/`、排除变形表噪音、多节点拼接），缩进在 `- id:` 内部 |
| `field_priority` | **`dictionaries.<lang>` 语种级（与 `sources:` 同级）** | 控制**多本词典之间的排序与自动预填优先级**（按 `ipa`/`word_audio`/`definition`/`examples` 四栏独立排序），切勿缩进到 `- id:` 内部；也可直接在网页设置抽屉可视化拖拽调整 |
| `assets_dir` | `sources[]` 单本词典 | 原词典配套 `.css`/`.js`/图片所在目录，配置后右栏「原词典排版」逃生舱自动在隔离沙箱中加载真实样式 |
| `example_sort_mode` | `dictionaries.<lang>` 语种级 | 多词典例句展示顺序：`by_priority`（按优先级词典分块）\| `interleave`（多词典轮询混排） |

---

## 三、`L2_CSS` 选择器与 `field_transforms` 技术契约

> **铁律：严禁依据 GoldenDict / 欧路词典 / MDict GUI 渲染后的 DOM 编写选择器！**
> 第三方软件会注入自定义节点或执行词典 JS 篡改 DOM。唯一可信的样本来源是通过 `ankiloom adapt` 或 `ankiloom dump-raw --compact` 从 Raw SQLite 导出的纯净原始 HTML。

### 1. 全部 11 个受支持的 `selectors` 键

解析器基于 Python `BeautifulSoup4` (`lxml`) + `SoupSieve`，分为**发音作用域**与**义项/例句作用域**，并自动按 `<hr class="ankiloom-entry-sep"/>` 隔离多同形词条：

#### A. 发音作用域（Pronunciations）
| 选择器键 | 所属作用域 | 行为细节 |
| :--- | :--- | :--- |
| `entry_head` | 词条块根（可选） | 按词条头分块，隔离多同形词头（如 `record` n. / v.）的音标与音频配对 |
| `ipa` | `entry_head`（或根） | 使用 `get_text("", strip=False)` 折叠空白，绝不拆碎 `ˈæp<i>ə</i>l` 行内标签 |
| `word_audio` | `entry_head`（或根） | 提取 `sound://` 或 `mdd://` 链接，自动识别 `uk`/`gb`/`bre` 与 `us`/`ame` 口音；优先按 DOM 包含/最近公共祖先配对，避免动词变形表错配 |

#### B. 义项与例句作用域（Senses / Definitions / Examples）
| 选择器键 | 所属作用域 | 行为细节 |
| :--- | :--- | :--- |
| `sense_block` | 词条块根（可选） | 按义项分块；配置后自动为同块义项与例句分配 `sense_key` 实现联动排序与筛选 |
| `pos` | `sense_block` 或前置/祖先节点（可选） | 词性标签（按直接父节点归组同块多词性），提取释义时自动剥离避免重复 |
| `definition` | `sense_block`（或根） | 主释义节点（提取时自动无损剥离已命中的嵌套译文、内联词性与例句节点） |
| `definition_translation` | `sense_block`（或根） | 可选：双解词典中文释义，生成结构化 `translation` + `original_text`（前端支持双解/仅译文/仅原释切换） |
| `example_block` | `sense_block`（或根） | 单条例句容器（未配置时不提取例句） |
| `example_text` | `example_block`（可选） | 例句原文节点（缺省取 `example_block` 剥离音频与译文后的文本） |
| `example_translation` | `example_block`（可选） | 例句中文译文节点 |
| `example_audio` | `example_block`（可选） | 例句音频节点（提取 `href` / `src` / `data-sound`） |

### 2. SoupSieve 要点与 `field_transforms` 声明式原语
- 支持 `:scope > ...`、`:not(...)` 与逗号并列多选择器；不支持 CSS 伪元素（`::before`/`::after`），请用 `regex_rules` 补全符号。
- `field_transforms` 支持作用于 `ipa`、`pos`、`definition`、`definition_translation`、`example_text`、`example_translation`：

| 原语 | 类型 | 默认值 | 作用 |
| :--- | :--- | :--- | :--- |
| `multi_match` | `"split" \| "join"` | `"split"` | 同一作用域命中多节点时拆分或合并 |
| `join_with` | `string` | `" "` | `multi_match: "join"` 连接符 |
| `inherit_previous` | `bool` | `false` | 仅 `ipa`：后续子块有音频无音标时沿用上一个有效音标 |
| `exclude_selectors` | `list[string]` | `[]` | 提取前从子树中剔除的噪声选择器（如动词变形表、交叉引用块） |
| `regex_rules` | `list[{pattern, replace}]` | `[]` | 按序执行 `re.sub`（保存时预编译校验，非法正则报 `422 E-CFG-SCHEMA`） |

- 配置 `assets_dir` 后，右栏「原词典排版」逃生舱自动在隔离沙箱（`sandbox="allow-scripts"`）中加载配套 `.css`/`.js`/图片并桥接 `sound://` 试听。

---

## 四、让 AI 帮你完成适配（两条标准闭环路线）

### 路线 A：普通网页对话框用户（ChatGPT / DeepSeek / Claude / Kimi）

1. **打开精简提示词包（~10KB）**：
   - 若刚运行过 `uv run ankiloom setup "./MyDicts"`，系统**已自动生成** `./data/ai_brief_<dict_id>.txt`，直接打开即可，**无需重复运行 `adapt`**。
   - 仅当你想指定特定样本词（`--word "record"`）或为已有旧词典重新生成时，运行：
     ```bash
     uv run ankiloom adapt "en_learner"
     ```
     命令自动按 `id` 反查索引、全库跨步抽取 2 个代表词、折叠重复兄弟节点瘦身 HTML（100% 保留类名与 `sound://`），输出 `./data/ai_brief_en_learner.txt`。
2. **发给 AI 并按位置粘贴配置**：把文件内容整段发给 AI，将返回的 `selectors` / `field_transforms` 贴入对应 `- id: "en_learner"` 条目下，将 `field_priority` 放在与 `sources:` 同级的 `dictionaries.<lang>.field_priority` 下（或在网页右上角 **设置抽屉 → 高级 YAML** 保存热重载，多词典排序也可在 **快捷配置** 直接拖拽保存），按需把 `trigger_mode` 改为 `"always"`。
3. **确定性验收**：
   ```bash
   uv run ankiloom check "en_learner" --json
   ```
   不传词头时会自动抽取 3 个代表词。检查 `diagnostics` 是否为空 `[]`、`mdd_exists` 是否为 `true`。若有异常，把精简 JSON 贴回给 AI，通常 1 轮即可修正。

### 路线 B：AI Coding Agent 一键端到端闭环（Claude Code / Cursor / Antigravity）

只需把本地词典目录路径交给 Agent：

````markdown
请帮我把本地词典目录 `"./MyDicts"` 全自动接入 AnkiLoom 并验收通过：
1. 先运行 `uv run ankiloom setup "./MyDicts"` 完成初始化、语种识别、智能 MDD 过滤建库与挂载。
2. 对新挂载的每本 `.mdx` 词典，运行 `uv run ankiloom adapt "<dict_id>"` 读取瘦身 HTML 样本与规则，严禁修改业务代码，仅使用受支持的 `selectors` 与 `field_transforms` 更新 `config.local.yaml`（并按需将主力词典改为 `trigger_mode: "always"`、填好 `field_priority`）。
3. 运行 `uv run ankiloom check "<dict_id>" --json` 验收，确保测试词 `found == true`、`diagnostics == []`、无意外 `selector_hits == 0`、音标/义项/例句干净无串位且含音频词典 `mdd_exists == true`。
4. 若未通过则结合 `dump-raw --compact` 与诊断 JSON 迭代修正直至全绿，最后运行 `uv run ankiloom doctor` 汇总汇报。
````

---

## 五、匿名化配置范例

### 范例 A：双解学习词典（同形词头隔离 + 词性 + 义项例句联动）
```yaml
- id: "en_learner"
  label: "双解学习词典"
  enabled: true
  tier: "L2_CSS"
  trigger_mode: "always"
  raw_sqlite_path: "./data/dicts/en_learner.sqlite"
  assets_dir: "./my_dicts/en/en_learner"
  selectors:
    entry_head: "span.entryhead"
    ipa: "span.proncodes"
    word_audio: ":scope > a[href^='sound://hwd/']"
    sense_block: "span.sense"
    pos: "span.pos"
    definition: "span.def"
    definition_translation: "span.defcn"
    example_block: "span.example"
    example_text: "span.ex-en"
    example_translation: "span.ex-zh"
    example_audio: "a[href^='sound://exa/']"
  field_transforms:
    ipa:
      inherit_previous: true
      exclude_selectors: ["div.verb-forms"]
```

### 范例 B：专项发音词典（按需补充 + 伪元素斜杠 `/` 补全）
```yaml
- id: "en_pron_guide"
  label: "专项发音词典"
  enabled: true
  tier: "L2_CSS"
  trigger_mode: "on_demand"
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
          replace: "/\\1/"
```

### 范例 C：日语词典（多选择器拼接假名与音调 + 一对多 `@@@LINK=`）
```yaml
- id: "ja_monolingual"
  label: "日语国语辞典"
  enabled: true
  tier: "L2_CSS"
  trigger_mode: "always"
  raw_sqlite_path: "./data/dicts/ja_monolingual.sqlite"
  selectors:
    entry_head: "span.head-group"
    ipa: "span.accent-kana, span.kanji-head"
    word_audio: "a[href^='sound://']"
    sense_block: "div.sense-group"
    definition: ":scope > p.meaning:not(.ref-note)"
    example_block: ":scope > p.meaning:not(.ref-note) > span.example"
  field_transforms:
    ipa:
      multi_match: "join"
      join_with: " "
      inherit_previous: true
```
