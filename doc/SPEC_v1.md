# AnkiLoom V1.1 系统设计规范（Spec）

> **给编码 Agent 的协作指令（How to use this Spec）**：
> 本文档定义了 `AnkiLoom`（V1 基线 + V1.1 多源词典调度与侧滑配置抽屉增量）的产品边界、数据主权原则、核心契约与验收红线，**不预设具体代码实现**。
> 请先通读本文档与根目录的 `AGENTS.md`，在编写业务代码前自主拟定**分阶段实施计划（目录骨架、模块划分、依赖清单与验收命令）**，经人类确认后按里程碑推进。凡标注“明确排除”或“严禁”的条款均为硬性约束，禁止自行扩展。

---

## 1. 项目定位与数据主权（Identity & SSOT）

**AnkiLoom** 是面向 Anki 用户的本地制卡中台与极速审核工作台，核心目标是打通“生词进料 → 本地多词典与音频聚合 → 人工键盘流挑例句 → Anki 推送”的极简闭环。

### 1.1 核心主权原则：Anki 是唯一真理源（Single Source of Truth）

为彻底消除多端写入冲突，系统采用**生命周期交接模型**，全局只存在三条互不交叉的单向数据流：

| 数据流 | 触发场景 | 单向路径 | 所有权说明 |
| :--- | :--- | :--- | :--- |
| **1. 新词入库（Intake）** | 收集了一批生词准备制卡 | 进料源（只读 `.xlsx`/`.csv` 或网页纯文本粘贴） → 工作台审核 → `addNote` 推入 Anki | 推送成功后所有权永久移交 Anki，**绝不回写进料表** |
| **2. 旧卡返工（Re-loom）** | 复习时对旧卡例句或音频不满 | Anki 端打指定旗标（默认橙旗 `flag:2`） → 工作台拉取返工 → `updateNoteFields` 原地更新并摘旗 | 仅更新配置允许的装配字段，**严禁覆盖用户在 Anki 手写的备注/词源等字段** |
| **3. 资产快照（Snapshot）** | 需要全局检索、统计或表格冷备份 | AnkiConnect 单向全量拉取 → 导出带时间戳的只读 `.xlsx`/`.csv` | 纯下游产物，永不反向导入 |

### 1.2 三端职责硬切割（严禁越界开发）

| 载体 | V1 / V1.1 唯一职责 | 明确排除（严禁开发） |
| :--- | :--- | :--- |
| **进料源（Excel / CSV / 纯文本）** | 轻量生词投递口（仅读取词头、可选语种与备注） | **严禁回写 Excel**、不做 OneDrive 文件锁检测、不做 `.bak` 备份轮转 |
| **AnkiLoom 本地工作台** | **单屏聚焦消费待审队列**：听音、选例句、微调释义、放行推送，以及通过**右侧滑出式配置抽屉**完成高频词典调度、模型/TTS 切换、原始 YAML 校验编辑与连通性自检 | **严禁开发**：多页路由、列表管理页、多条件筛选器、历史审计页、统计图表、独立配置路由页（设置功能严格限定在右侧滑出抽屉内） |
| **Anki（桌面 + 移动）** | 唯一长期数据库、复习期补充笔记/词源、FSRS 调度与跨端同步 | 不做内置 SRS 复习端、不魔改 AnkiWeb、不自建同步服务 |

### 1.3 V2 架构预留（V1/V1.1 仅保持抽象命名，不实现功能）

内部流转对象统一命名为领域无关的 `CardProposal`，底层词典查询与提案引擎保持独立 Service 边界，以便 V2 低成本挂载“非语言笔记 LLM 拆卡插件”或封装为 MCP Server。

---

## 2. 技术栈与运行时约束（Tech Stack & Runtime）

* **后端**：Python 3.13+（强制 `uv` 管理项目沙箱）、FastAPI、Pydantic v2、`ruamel.yaml`（保注释配置读写与原子落盘）、`openpyxl`（仅用于进料只读解析与快照导出）、`edge-tts`（默认 TTS 兜底）、SQLite。
* **前端**：Vite + React + Tailwind CSS，构建为纯静态产物（`dist/`）后**直接由 FastAPI 静态托管**。运行时单进程、单端口，零跨域与双服务部署负担，**严禁引入前端多页面路由**。
* **并发约束**：仅使用 FastAPI 原生 `asyncio` 后台任务，**严禁引入 Redis、Celery 等外部中间件**。
* **媒体转码**：检查 `.mdd` 音频二进制头魔数，遇到 `.spx`（Speex）或原始 ADTS `.aac` 时按需调用本地 `ffmpeg` 转码为 MP3 并缓存（无 `ffmpeg` 时 `.spx` 走 `E-MDD-MISS` 降级 TTS，`.aac` 按原生 `audio/aac` 安全透传）。
* **配置隔离**：仓库仅提交 `config.template.yaml`，真实路径与密钥存放于 `.gitignore` 忽略的 `config.local.yaml`；API Key 支持 `${ENV_VAR}` 环境变量注入，配置加载时自动读取同级/工作目录 `.env`（系统环境变量优先级高于 `.env`，且不污染全局 `os.environ`）。

---

## 3. 核心数据契约（Core Data Contracts）

### 3.1 进料源输入契约（Intake Input）

支持两种只读导入方式，除 `headword` 外其余列均可选；系统导入时必须保留所有未声明的自定义列至 `raw_row` 字典，供下游 YAML 模板按需透传。

1. **表格文件导入（`.xlsx` / `.csv`）**：
   * 读取 `.xlsx` 时先拷贝临时副本或以 `read_only=True, data_only=True` 打开，**绝对只读**，避免任何占用或破坏原表。
   * 识别核心列：`headword`（必填，自动去首尾空格）、`lang`（可选，缺省取配置默认语种）、`context_hint`（可选，限定词性/语境，注入词典筛选与 LLM 提示词）。
   * 其余任意用户自定义列（如 `pos`、`level`、`notes`）全部原样存入 `raw_row`。
2. **纯文本批量粘贴（Quick Paste）**：
   * 支持在工作台粘贴多行文本，每行格式为 `headword` 或 `headword<TAB>context_hint`，默认归属当前选中语种。
   * 前端输入框拦截 `Tab` 键直接插入 `\t`，并支持将剪贴板 HTML 表格单元格自动还原为 `\t` 分隔；后端除字面 `\t` 外，兼容 2 个及以上连续空格、不换行空格（NBSP）与全角空格分隔，同时严格保留单空格英文短语（如 `break down`）。

### 3.2 内部核心对象：`CardProposal`

所有上游来源（多源词典引擎、Anki 返工拉取、未来 V2 扩展）均归一化为 `CardProposal`：

```yaml
proposal_id: "550e8400-e29b-41d4-a716-446655440000"
mode: "create"                        # create（新词入库） | reloom（旧卡旗标返工）
domain: "lexical"                     # lexical | general（V2 预留）
lang: "en"
status: "ENRICHED"
anki_note_id: null                    # create 模式为空；reloom 模式为目标旧卡 Note ID
raw_row:                              # 进料表的原始自定义列透传字典（仅 create 模式）
  pos: "noun"
  level: "C1"

selected_fields:                      # 审核确认后准备输出的装配字段
  headword: "record"
  ipa: "/ˈrek.ɔːd/"
  word_audio_uri: "mdd://ldoce6/record_us_n.mp3"
  definition: "n. 纪录；唱片"
  example_text: "She broke the world record in 2024."
  example_translation: "她在 2024 年打破了世界纪录。"
  example_audio_uri: "mdd://ldoce6/ex_88421.mp3"
  extra:                              # 语种或领域扩展字段（如 pitch_accent）
    pitch_accent: null

candidates:                           # 候选池（多源并集去重，仅用于工作台试听与点选）
  pronunciations:
    - system: "ipa"                   # ipa | pitch_accent | kana | pinyin | other
      variant: "uk"
      value: "/ˈrek.ɔːd/"
      audio_uri: "mdd://oald9/record__gb_1.mp3"
      source: "oald9"
      source_dict: "oald9"            # 词典 ID（V1.1 必填）
      source_label: "牛津高阶 9"       # 展示名（V1.1 必填）
  examples:
    - id: "ex_1"
      text: "She broke the world record in 2024."
      translation: "她在 2024 年打破了世界纪录。"
      audio_uri: "mdd://ldoce6/ex_88421.mp3"
      source: "ldoce6"
      source_dict: "ldoce6"
      source_label: "朗文 6"
    - id: "ex_2"
      text: "Keep a record of all expenses."
      translation: "记录所有开支。"
      audio_uri: null                 # 选中时按配置自动触发 TTS 合成
      source: "oald9"
      source_dict: "oald9"
      source_label: "牛津高阶 9"

raw_html_refs:                        # 逃生舱：按需拉取原词典 HTML
  - dict_id: "ldoce6"
    entry_key: "record"
available_on_demand_dicts:            # 当前语种已启用的 on_demand 补充词典按钮清单（V1.1）
  - id: "etymonline"
    label: "词源词典"
    tier: "L2_CSS"
    triggered: false
parser_trace:
  tier_used: "L2_CSS"                 # L1_JSON | L2_CSS | L3_LLM
  cache_hit: true
  sources_used: ["oald9", "ldoce6"]   # 本次实际命中的词典 ID 列表
  pending_l3_dicts: []                # 待后台慢路径（SSE）补跑的 L3 词典 ID 列表
```

### 3.3 虚拟媒体 URI 协议

严禁将 `.mdd` 全量解包落盘。审核阶段统一传递虚拟 URI，后端通过 `/api/media/stream?uri=...` 流式代理试听；仅在推送 Anki 时按二进制内容哈希命名并调用 `storeMediaFile` 幂等上传：

| URI 前缀 | 解析源 | 推送 Anki 时的确定性文件名 |
| :--- | :--- | :--- |
| `mdd://{dict_id}/{resource_path}` | 对应词典 SQLite 中的 MDD BLOB | `ankiloom_mdd_{md5前12位}.mp3`（`.spx`/`.aac` 按需转码，无 `ffmpeg` 时 `.aac` 保留 `.aac`） |
| `tts://{engine}/{voice}/{text_hash}` | 本地 TTS 缓存目录（未命中时即时合成） | `ankiloom_tts_{md5前12位}.mp3` |
| `local://{relative_path}` | 本地指定音频文件 | `ankiloom_loc_{md5前12位}.mp3` |

---

## 4. 状态迁移矩阵（State Transition Matrix）

状态枚举：`PENDING`（待解析）→ `ENRICHED`（已备选、待审核）→ `APPROVED`（已审定、待推送）→ `SYNCED`（已推入 Anki）；以及 `SKIPPED`（跳过）、`ERROR`（异常）。

| 当前状态 | 触发事件 | 前置条件（Guard） | 系统动作 | 目标状态 | 失败回滚策略 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 外部进料 | `INTAKE_IMPORT` | `headword` 非空；**Anki 在线时**未命中「本地活跃队列（`PENDING`/`ENRICHED`/`APPROVED`）∪ Anki 实时 `findNotes`」（已在 Anki 删除的旧卡允许重导）；**Anki 离线时**须用户显式确认降级（`allow_offline_fallback=true`），方改用本地历史（含 `synced_headwords` 与 `SYNCED`）强行拦重 | 创建 `mode="create"` 提案写入 `workbench.db` | `PENDING` | 已存在词头自动跳过并汇总计数；Anki 离线且未确认降级时返回 `503 E-ANKI-OFF` 提醒先开启 Anki |
| Anki 旗标卡 | `PULL_FLAGGED` | AnkiConnect 在线，检索到带 `reloom_flag` 的卡片 | 读取词头与 `anki_note_id`，创建 `mode="reloom"` 提案 | `PENDING` | Anki 离线时提示 `E-ANKI-OFF` |
| `PENDING` | `RUN_ENRICH` | 存在对应 `lang` 的启用词源 | 按语种分组执行四步多源调度（`always` 并行池 → `fallback` 条件兜底 → 暴露 `on_demand` 清单），并集去重与字段级择优后按单词典缓存至 `dict_cache.db` | `ENRICHED` | 无词典命中或个别索引缺失时记录告警，仍置 `ENRICHED` 允许手填或 AI 造句 |
| `ENRICHED` | `ON_DEMAND_ENRICH` | 指定 `dict_id` 归属当前 `lang` 且 `enabled == true` | 单独解析该词典并增量追加 `candidates` 与 `raw_html_refs`，**严禁覆盖用户已编辑的 `selected_fields`**，并广播 SSE | `ENRICHED` | 索引缺失或未命中时返回空新增列表并记录告警，不影响已有候选与表单 |
| `ENRICHED` | `USER_APPROVE` | 必填映射字段非空；若选中无原生音频例句且开启 TTS，需合成就绪 | 锁定 `selected_fields` 与媒体 URI | `APPROVED` | 停留在 `ENRICHED`，前端高亮缺失项 |
| `ENRICHED` | `USER_SKIP` | 无 | 标记跳过（若为 `reloom` 模式，可选是否同步摘旗） | `SKIPPED` | 无副作用 |
| `APPROVED` | `PUSH_ANKI` | AnkiConnect 在线且目标卡组/模板存在 | 1. 哈希上传媒体；2. `create` 调 `addNote`；`reloom` 仅将 `reloom_updatable_fields` 传入 `updateNoteFields` 并自动清除返工旗标 | `SYNCED` | 保持 `APPROVED` 留存本地队列等待补推；记录失败原因 |
| 任意状态 | `EXPORT_SNAPSHOT` | AnkiConnect 在线 | 单向拉取指定牌组全量笔记，写出 `anki_snapshot_{YYYYMMDD_HHMM}.xlsx` | 不影响队列状态 | 报错提示，不影响本地数据库 |

---

## 5. 分层多源词典引擎、配置规范与管理 API（V1.1）

### 5.1 词典架构：无损原始索引 + 按需懒解析

1. **Raw Layer（只读索引层）**：通过 CLI 预处理脚本将 `.mdx`/`.mdd` 转为本地只读 SQLite KV 库（保留原始 HTML、记录 `@@@LINK=` 跳转、索引音频 BLOB），**不做全量 HTML 清洗**。
2. **Canonical Layer（三层降本提取 + 单词典缓存）**：仅查词时按需解析，结果按 `(dict_id, headword_norm, parser_version)` 分词典独立持久化至 `dict_cache.db`：
   * **L1（标准 JSON）**：直读 Kaikki（Wiktionary JSONL）、Yomitan 词典包等原生结构化词源。
   * **L2（配置驱动 CSS）**：主力版权 MDX（如朗文、牛津）通过 YAML CSS 选择器提取音标、释义、例句及绑定音频。
   * **L3（正则保音频 + LLM 洗文本）**：老旧复杂 MDX 先用正则提取真实 `sound://` 白名单，再将精简纯文本交由小模型按 JSON Schema 结构化提取并永久缓存。

### 5.2 分语种多源四步调度与聚合规则（V1.1）

查询词条 `(lang, headword)` 时，引擎严格按四步执行，**禁止命中单本后短路终止**：

| 阶段 | 筛选条件 | 执行策略 | 响应链路 |
| :--- | :--- | :--- | :--- |
| **1. 语种路由** | `source.enabled == true` 且归属当前 `lang` | 隔离其他语种词典，跨语种词典通过配置显式挂载至对应语种组；SQLite 缺失时告警跳过，不阻塞同语种其他词典 | 内存过滤 |
| **2. `always` 并行池** | `trigger_mode == "always"` | 所有 L1/L2 词典并发查本地 SQLite；若存在未命中缓存的 `always` L3 词典，记入 `pending_l3_dicts` 转入异步慢路径防阻塞 | L1/L2 走快路径（小于 50ms 上屏）；L3 走 SSE 慢路径补位 |
| **3. `fallback` 条件兜底** | `trigger_mode == "fallback"` | 待 `always` 池完成后检查 `fallback_when`（支持 `ipa_empty`、`word_audio_empty`、`definition_empty`、`examples_empty`），任一满足则按配置顺序触发 | L1/L2 立即合并；未缓存 L3 记入 `pending_l3_dicts` 走 SSE 推入前端 |
| **4. `on_demand` 手动触发** | `trigger_mode == "on_demand"` | 默认跳过，仅向前端返回可点选的补充词典按钮清单；用户点击后单独触发该词典并增量合并进当前 `CardProposal` | 按需触发，单次请求返回并广播 SSE |

**候选池并集去重与字段择优规则**：
* **候选池（`candidates`）并集与去重**：
  * 每条 `pronunciation` 和 `example` 必须携带 `source_dict`（词典 ID）与 `source_label`（展示名）。
  * **例句去重规则**：对例句做小写化、去首尾空白及标点归一化后比对。若多本词典出现相同例句，**优先保留自带 `audio_uri` 的条目**；若均有或均无音频，则保留在 `field_priority.examples` 中顺位更高的词典条目（若胜出方缺翻译而落败方有翻译，可补全翻译）。
  * **排序规则**：合并后的候选例句按对应词典在 `field_priority.examples` 中的顺序排列；同一词典内，自带原生音频的例句排在无音频例句之前。
* **默认预填（`selected_fields`）字段级择优**：
  * `ipa`、`word_audio_uri`、`definition`、`example_text` 四个槽位各自独立按 `field_priority` 瀑布流取首个非空命中值（不覆盖已存在的人工编辑）。
* **配置热改缓存复用**：
  * `dict_cache.db` 按 `(dict_id, headword_norm, parser_version)` 分词典独立缓存解析结果。用户在抽屉中调整词典开关、标签或优先级后，**严禁清空已有单词典缓存**，仅重新执行轻量聚合即可生效。

### 5.3 `config.local.yaml` 核心契约（V1.1，已废弃旧版扁平 `sources` + `priority_by_lang` 格式）

> **破坏性变更说明**：V1 扁平字段 `dictionaries.sources` 与 `dictionaries.priority_by_lang` 已彻底废弃，配置校验器遇到上述旧键将直接返回 Schema 校验错误；所有词典源必须按 ISO 639-1 语种代码分组配置。

```yaml
version: "1.1"

storage:
  default_intake_path: "/path/to/inbox.xlsx"    # 可选默认进料路径，也支持网页端直接选文件或粘贴
  intake_sheet_name: "Inbox"
  snapshot_export_dir: "./data/snapshots"
  sqlite_state_db: "./data/workbench.db"
  sqlite_dict_cache_db: "./data/dict_cache.db"
  tts_cache_dir: "./data/tts_cache"

runtime:
  default_lang: "en"
  prefetch_window: 3                            # N+3 滑动窗口预取
  background_concurrency: 2                     # P2 后台预热最大并发数

# 统一走 OpenAI 兼容协议，改配置无缝切换 Ollama / 云端模型
llm:
  default_provider: "local_ollama"
  providers:
    local_ollama:
      base_url: "http://127.0.0.1:11434/v1"
      api_key: "ollama"
      model: "qwen2.5:7b"
      timeout_sec: 30
      max_retries: 2
      supports_json_schema: true
      warmup_on_startup: true                   # 启动时后台异步预热加载模型权重
      extra_body:
        keep_alive: "20m"                       # 防止 Ollama 闲置 5 分钟卸载显存
    cloud_fast:
      base_url: "https://api.openai.com/v1"
      api_key: "${ENV_LLM_API_KEY}"
      model: "gpt-4o-mini"
      timeout_sec: 20
      max_retries: 2
      supports_json_schema: true
  task_routing:
    l3_mdx_extraction: "local_ollama"
    example_generation: "cloud_fast"

tts:
  enabled: true
  default_engine: "edge_tts"
  voices:
    en: "en-GB-SoniaNeural"
    ja: "ja-JP-NanamiNeural"
  auto_generate_on_select: true

dictionaries:
  en:
    sources:
      - id: "oald9"
        label: "牛津高阶 9"
        enabled: true
        tier: "L2_CSS"                          # L1_JSON | L2_CSS | L3_LLM
        trigger_mode: "always"                  # always | fallback | on_demand
        raw_sqlite_path: "./data/dicts/oald9.sqlite"
        parser_version: "1.0.0"
        selectors:
          ipa: ".PronCodes .PRON"
          word_audio: "a.speaker[href^='sound://']"
          sense_block: ".Sense"
          definition: ".DEF"
          example_block: ".EXAMPLE"
          example_audio: "a.speaker.exafile[href^='sound://']"

      - id: "ldoce6"
        label: "朗文 6"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/ldoce6.sqlite"
        parser_version: "1.0.0"
        selectors: { ... }

      - id: "collins_legacy"
        label: "柯林斯旧版"
        enabled: true
        tier: "L3_LLM"
        trigger_mode: "fallback"
        fallback_when:                          # 仅当 always 池跑完后满足任一条件才触发
          - "examples_empty"
          - "definition_empty"
        raw_sqlite_path: "./data/dicts/collins.sqlite"
        regex_preserve_audio: "sound://[^\"'\\s]+"

      - id: "etymonline"
        label: "词源词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "on_demand"               # 平时不跑，工作台按需点击触发
        raw_sqlite_path: "./data/dicts/etym.sqlite"

    # 字段级默认预填优先级（排序靠前优先；候选池展示顺序亦以此为基准）
    field_priority:
      ipa: ["oald9", "ldoce6"]
      word_audio: ["ldoce6", "oald9"]
      definition: ["ldoce6", "oald9", "collins_legacy"]
      examples: ["ldoce6", "oald9", "collins_legacy"]
  ja:
    sources: []
    field_priority:
      ipa: []
      word_audio: []
      definition: []
      examples: []

# 下游输出端：声明式模板映射（兼容任意复杂 Anki 模板）
anki:
  connect_url: "http://127.0.0.1:8765"
  api_version: 6
  reloom_flag: 2                                # 1=红, 2=橙, 3=绿, 4=蓝...
  mappings:
    en:
      deck: "Language::English::Core"
      note_type: "Vocab_Audio_v1"
      dedup_field: "Word"                       # 进料查重依据字段
      tags: ["ankiloom", "lang::en"]
      fields:
        Word: "{{ selected_fields.headword }}"
        IPA: "{{ selected_fields.ipa }}"
        WordAudio: "{{ selected_fields.word_audio_uri | to_anki_sound }}"
        Meaning: "{{ selected_fields.definition }}"
        Sentence: "{{ selected_fields.example_text }}"
        SentenceTrans: "{{ selected_fields.example_translation }}"
        SentenceAudio: "{{ selected_fields.example_audio_uri | to_anki_sound }}"
        # 优先透传进料表自定义列 notes，缺省自动回退至核心列 context_hint，后续在 Anki 复习期自由补充
        Notes: "{{ raw_row.notes or proposal.context_hint or '' }}"
      # Re-loom 返工更新白名单：仅允许覆盖以下字段，绝对保护 Notes 等用户手写字段
      reloom_updatable_fields:
        - "IPA"
        - "WordAudio"
        - "Meaning"
        - "Sentence"
        - "SentenceTrans"
        - "SentenceAudio"
```

### 5.4 V1.1 配置管理、按需补充与连通性自检 API 契约（FastAPI）

| 方法与路径 | 用途 | 关键行为与返回契约 |
| :--- | :--- | :--- |
| `POST /api/proposals/{id}/enrich/{dict_id}` | 触发单本 `on_demand` 词典补充当前卡片 | 执行指定词典解析并增量合并进当前 `CardProposal`（**严禁覆盖用户已手动修改过的 `selected_fields`**），广播 SSE 并返回新增候选明细（`added_pronunciations`、`added_definitions`、`added_examples`、`added_count`）及更新后的 `proposal` |
| `GET /api/config` | 获取结构化配置供抽屉 Tab 1 渲染 | 返回脱敏后的配置 JSON（若 `api_key` 为明文则掩码脱敏，若为 `${ENV_VAR}` 则保留变量名标示，附带 `api_key_is_env` / `api_key_configured` 状态） |
| `PUT /api/config` | 保存抽屉 Tab 1 的可视化改动 | 使用 `ruamel.yaml` round-trip 模式保留原有注释且不覆写 `api_key` 更新指定区块，经 Pydantic 校验通过后**原子写入** `config.local.yaml`（绝不覆盖 `config.template.yaml`）并热重载内存配置（不清空 `dict_cache.db`） |
| `GET /api/config/raw` | 获取原始 YAML 文本供抽屉 Tab 2 编辑 | 直接返回 `config.local.yaml` 纯文本内容（`text/plain; charset=utf-8`） |
| `PUT /api/config/raw` | 校验并保存原始 YAML 文本 | 依次执行 `ruamel.yaml` 语法解析 + Pydantic Schema 强校验（兼容纯文本或 JSON `{content}` 请求体）。失败返回 `422` 及精确报错（`error_code: E-CFG-YAML | E-CFG-SCHEMA`，含语法行列号 `line`/`column` 或字段路径 `errors[].loc`），**绝不写入磁盘**；成功则原子落盘并热重载 |
| `POST /api/health/check` | 一键连通性自检 | 并发探测（单项超时上限 3 秒）：AnkiConnect 连通性与版本、各已配置 LLM Provider 可用性（`GET /models`）、TTS 引擎与缓存目录状态、每本启用词典的 SQLite 文件存在性与可读性；返回 `{status: "ok" | "degraded" | "error", checked_at, total_latency_ms, anki, tts, llm_providers, dictionaries}` |

---

## 6. 极简单屏工作台、侧滑配置抽屉与键盘流契约（Minimalist UI）

前端采用**无路由单屏设计**，布局由固定三块主视图与右侧滑出式配置抽屉组成：

1. **顶部极简操作条（高度不超过 48px）**：
   * 左侧：当前模式标签（`新词入库` / `旧卡返工`）、待审队列进度（如 `3 / 18`）、AnkiConnect 状态指示灯。
   * 右侧：四个轻量业务按钮——`导入/粘贴`（弹出极简浮层选文件或粘文本）、`拉取返工旗标`、`推送至 Anki`、`导出快照`——以及最右侧的**齿轮图标按钮**（点击展开右侧滑出式配置抽屉）。
2. **主审核区（一屏一词）**：
   * 词头 + IPA/音调切换标签（含极简词典**来源徽标**）+ 单词发音播放；
   * 自动预填的释义微调框；
   * 编号 `1` 到 `5` 的候选例句卡片（右上角显示词典**来源徽标** + `真人原声` / `TTS 兜底`角标）；
   * **按需补充栏**：若当前词条所属语种配置了 `on_demand` 且启用的词典，在候选例句区底部展示一行紧凑按钮（如 `+ 词源词典`），点击后显示加载态并将结果无刷新并入当前候选区（不覆盖正在编辑的释义）。
3. **右侧可折叠逃生舱抽屉（默认收起）**：`raw_html` 原词典排版逃生舱。
4. **右侧滑出式配置抽屉（Settings Drawer，默认收起，宽度 480px–560px，半透明遮罩）**：
   * **Tab 1：快捷配置与自检（可视化高频区）**
     1. **一键连通性自检面板**：顶部放置“测试所有连接”按钮，以绿/黄/红状态灯列出 AnkiConnect、TTS、各 LLM Provider 及各启用词典 SQLite 索引的探测结果与耗时（ms）。
     2. **分语种词典管理**：顶部提供语种切换标签（如 `EN` / `JA`）。每本词典渲染为紧凑卡片，支持开关切换（`enabled`）、拖拽或上移/下移按钮调整优先级顺序（重排时同步更新该语种 `field_priority`；仅改开关或模式时保留 YAML 精细字段优先级）、下拉切换触发模式（`always` / `fallback` / `on_demand`）、只读层级徽标（`L1` / `L2` / `L3`）。
     3. **模型与 TTS 快捷切换**：切换默认 LLM Provider、任务路由目标模型（`l3_mdx_extraction` / `example_generation`）及当前语种 TTS 开关与音色。
     4. 底部提供“保存并热重载”按钮，提交 `PUT /api/config`。
   * **Tab 2：高级 YAML（原始编辑区）**
     * 等宽字体纯文本编辑框（加载 `GET /api/config/raw`，拦截 `Tab` 键插入 2 空格），用于编辑 L2 CSS 选择器、`fallback_when` 精细条件、自定义 Anki 映射模板等低频复杂项。
     * 点击“校验并保存”调用 `PUT /api/config/raw`；若返回 `422`，在编辑器顶部以红色提示栏清晰展示 YAML 行列号或 Pydantic 字段错误路径，保留用户输入以便修正。

**全键盘流契约**（焦点位于输入框内时自动屏蔽单字母快捷键；**配置抽屉或导入弹窗打开期间必须全局挂起所有审核区快捷键**，并绑定 `Esc` 关闭抽屉/弹窗）：

| 快捷键 | 触发行为 |
| :--- | :--- |
| `1` 到 `5` | 选中对应序号的候选例句并立即自动试听（无原生录音时触发即时 TTS 合成） |
| `Space` | 重播当前例句音频；未选例句时重播单词发音 |
| `W` | 重播单词发音 |
| `R` | 展开 / 收起右侧 `raw_html` 原词典逃生舱 |
| `G` | 触发慢路径 LLM 现编 3 条贴合 `context_hint` 的候选例句（SSE 局部补位） |
| `Enter` / `Cmd+Enter` | 确认当前卡片（置为 `APPROVED`）并毫秒级切入下一词（`Cmd/Ctrl+Enter` 仅在无抽屉/弹窗遮挡时全局生效） |
| `S` | 跳过当前词（置为 `SKIPPED`）并切入下一词 |
| `Esc` | 优先关闭配置抽屉或导入浮层；无浮层时失焦当前输入框或收起 `raw_html` 抽屉 |

---

## 7. 性能、并发与零等待体验（Performance & Concurrency）

1. **SQLite WAL 强制开启**：初始化 `workbench.db` 与 `dict_cache.db` 连接时必须执行：
   ```sql
   PRAGMA journal_mode = WAL;
   PRAGMA synchronous = NORMAL;
   PRAGMA busy_timeout = 5000;
   PRAGMA foreign_keys = ON;
   ```
2. **三级优先级异步预热**：
   * **P0（当前第 N 词）**：未命中缓存时立即抢占执行，确定性数据在 50ms 内上屏；仅当 `parser_trace.pending_l3_dicts` 非空时投递 P0 慢路径 L3 任务。
   * **P1（N+3 滑动窗口预取）**：审核第 N 词时，后台优先并发预跑第 N+1 至 N+3 词的词典聚合与默认首条例句 TTS 预合成，确保切词延迟低于 20ms。
   * **P2（队列余量预热）**：按 `background_concurrency` 限流静默处理剩余 `PENDING` 词条。
3. **快慢分离 + SSE 渐进补位**：
   * 快路径（`GET /api/proposals/{id}`）仅读确定性数据与本地缓存，严禁阻塞等待 LLM/TTS。
   * 慢路径（`GET /api/proposals/{id}/stream`）通过 SSE 异步推送 L3 提取结果、AI 造句、按需词典补充或实时 TTS 就绪事件，前端局部无刷新渲染。

---

## 8. 异常兜底与防呆规则（Exception Matrix）

| 错误码 / 场景 | 触发场景 | 强制处理与兜底策略 |
| :--- | :--- | :--- |
| `E-INTAKE-DUP` | 进料词头命中重复校验（Anki 在线时为「本地活跃队列 ∪ Anki 实时牌组」；Anki 离线确认降级后为「本地活跃队列 ∪ 保留的本地已同步历史」） | 自动过滤跳过，导入结束时弹出摘要提示（例如“导入 12 词，自动跳过 5 个重复词”；离线降级时额外标注按本地历史去重） |
| `E-MDX-LINK` | `@@@LINK=` 跳转存在死链或超过 3 跳循环引用 | 维护 `visited` 集合终止环路，回退词干还原模糊检索并展示相近词头 |
| `E-MDD-MISS` | HTML 引用的音频在 `.mdd` 缺失或为 `.spx` 格式 | 缺失则置空并自动回退 TTS；`.spx` 有 `ffmpeg` 则转码 MP3 缓存，缺失 `ffmpeg` 走 `E-MDD-MISS` 降级 TTS（原始 ADTS `.aac` 缺失 `ffmpeg` 时按 `audio/aac` 安全透传） |
| `E-LLM-FMT` / `E-LLM-REQ` | 模型输出含思考标签/冗余文本/非法 JSON，或上游鉴权、连接、超时失败 | 解析前清洗思考标签（`<think>`/`<reasoning>` 等）、零宽字符、代码围栏、冗余解释与外层尾随逗号；格式错最多带错重试 2 次，L3 失败降级纯文本并展开 `raw_html`，AI 造句接口捕获异常返回结构化 JSON（422/502/503/504），前端兜底非 JSON 错误响应 |
| `E-LLM-URI` | LLM 幻觉篡改或伪造 `mdd://` 路径 | 强制比对正则预抽取白名单，**无条件丢弃**非法路径并记录告警日志 |
| `E-ANKI-OFF` | 进料查重、推送或拉旗标时桌面 Anki 未启动（3 秒超时） | 顶栏亮黄灯提示；进料时默认 `503` 拦停并保留用户输入，提示开启 Anki 重试或显式确认改用本地历史强行去重；推送时已审卡片保持 `APPROVED` 留在本地队列等待补推 |
| `E-ANKI-404` | Re-loom 更新时对应 `anki_note_id` 已被手动删除 | 中止单条更新并标红，前端提供“转为新卡重建”或“跳过”选项 |
| `E-ANKI-DUP` | `addNote` 时 Anki 仍报首字段重复（如绕过查重或手动并发建卡） | 反查已有 Note ID，弹窗交由用户选择“跳过”或“仅更新白名单字段” |
| `E-CFG-YAML` / `E-CFG-SCHEMA` | 抽屉 Tab 2 提交语法错误、缺失必填项或遗留 V1 扁平字段的 YAML | 后端返回 `422` 及精确行列号或字段路径，**绝不写入磁盘**，内存保持上一份合法配置；前端顶部红框展示错误并保留用户输入 |
| 热重载词典索引缺失 | 新启用或配置的某本词典 SQLite 路径不存在 | 允许保存配置，但在 `POST /api/health/check` 中标记该词典为 `error`；查词调度自动跳过缺失索引并记录告警，绝不阻塞同语种其他词典 |
| `on_demand` 词典合并冲突 | 用户修改表单后点击按需补充词典 | 仅增量追加新的 `candidates` 与 `raw_html_refs`，**严禁覆盖用户已在输入框修改过的 `selected_fields`** |
| 抽屉打开时误触热键 | 配置抽屉打开状态下按下 `1-5`/`Space`/`W`/`R`/`G`/`S`/`Enter` | 前端快捷键监听器检查抽屉开关状态，打开期间全局屏蔽审核区热键，仅响应 `Esc` 关闭抽屉 |

---

## 9. 验收红线（Definition of Done）

Agent 交付各里程碑时必须提供可执行的自动化测试（`uv run pytest` + 前端构建校验），覆盖以下硬指标：

1. **合成词典全链路测试**：测试代码动态生成一个微型 `.mdx`/`.mdd` 夹具（含普通词、`@@@LINK=` 跳转与测试音频），完整跑通转 SQLite 索引、词头查询、跳转防环与二进制流式读取。
2. **只读进料与透传去重测试**：验证含自定义列的 `.xlsx` 与纯文本导入不会修改原文件（mtime 校验），自定义列正确注入 `raw_row` 渲染至 Anki 字段，且已存在词头被双层去重准确拦截。
3. **返工安全边界测试**：Mock AnkiConnect 验证 `reloom` 模式仅将 `reloom_updatable_fields` 写入 `updateNoteFields`（绝不覆盖 `Notes` 字段），并在成功后自动清除旗标。
4. **LLM 幻觉拦截测试**：Mock 篡改 `mdd://` 路径的 L3 响应，断言 `E-LLM-URI` 规则成功剔除伪造路径。
5. **SQLite WAL 并发压测**：模拟后台预热持续写入同时前端并发发起 50 次查询与流读取，断言零 `database is locked` 异常。
6. **单向快照与极简前端校验**：验证快照导出可生成有效 `.xlsx`；前端静态构建零报错且无多页路由代码，快捷键流可闭环操作，配置抽屉打开时审核区热键处于屏蔽状态。
7. **多源并行与去重测试（V1.1）**：构造同语种 2 本 `always` 词典（含 1 条重复例句，其中一本带音频、一本无音频），断言两本均执行、重复例句保留带音频版本、同词典内原生音频靠前，且 `ipa` / `word_audio` / `definition` / `examples` 各自严格遵循 `field_priority` 择优。
8. **条件兜底触发测试（V1.1）**：构造 1 本 `always` 词典与 1 本 `fallback`（`examples_empty`）L3 词典；断言当 `always` 已返回例句时 L3 调用次数为 0，当 `always` 无例句时 L3 准确触发 1 次。
9. **按需合并防覆盖测试（V1.1）**：手动修改 `CardProposal` 的 `selected_fields.definition` 后调用 `POST /api/proposals/{id}/enrich/{dict_id}`，断言候选池与 `raw_html_refs` 新增词条且人工修改的释义原封不动。
10. **YAML 校验、保注释原子保存与热重载测试（V1.1）**：向 `PUT /api/config/raw` 提交语法错误与缺失必填字段的 YAML，断言返回 `422` 且磁盘 `config.local.yaml` 字节级未变；提交合法修改后断言原子落盘、内存配置热生效、`PUT /api/config` 保留注释与 `${ENV_VAR}` 且不清空 `dict_cache.db`。
