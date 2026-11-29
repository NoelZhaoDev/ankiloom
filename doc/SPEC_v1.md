# AnkiLoom V1.6 系统设计规范（Spec）

> **给编码 Agent 的协作指令（How to use this Spec）**：
> 本文档定义了 `AnkiLoom`（V1–V1.6：本地多词典聚合工作台、声明式 YAML 变换原语、逃生舱配套资源、结构化义项与例句联动、独立 `pos` 与声明式自维护字段、双通道 `.apkg`/随手投递 API/可选门禁，以及 V1.6 智能 `hybrid` 输出通道、统一 `ModelSchemaResolver` 与傻瓜化 CLI 快捷命令）的产品边界、数据主权原则、核心契约与验收红线。
> 请先通读本文档与根目录的 `AGENTS.md`，在编写业务代码前拟定**分阶段实施计划（改动文件清单与验收命令）**，经人类确认后按里程碑推进。凡标注“明确排除”或“严禁”的条款均为硬性约束，禁止自行扩展。

---

## 1. 项目定位与数据主权（Identity & SSOT）

**AnkiLoom** 是面向 Anki 用户的本地制卡中台与极速审核工作台，核心目标是打通“生词进料 → 本地多词典与音频聚合 → 人工键盘流挑例句 → Anki 推送”的极简闭环。

### 1.1 核心主权原则：Anki 是唯一真理源（Single Source of Truth）

为彻底消除多端写入冲突，系统采用**生命周期交接模型**，全局只存在三条互不交叉的单向数据流：

| 数据流 | 触发场景 | 单向路径 | 所有权说明 |
| :--- | :--- | :--- | :--- |
| **1. 新词入库（Intake）** | 收集了一批生词准备制卡 | 进料源（只读 `.xlsx`/`.csv` 或网页纯文本粘贴） → 工作台审核 → `addNote` 推入 Anki | 推送成功后所有权永久移交 Anki，**绝不回写进料表** |
| **2. 旧卡返工（Re-loom）** | 复习时对旧卡例句或音频不满 | Anki 端打指定旗标（默认橙旗 `flag:2`） → 工作台拉取返工 → `updateNoteFields` 原地更新并摘旗 | 仅更新配置允许的装配字段，**严禁覆盖用户在 Anki 手写的备注/词源等字段** |
| **3. 资产快照（Snapshot）** | 需要全局检索、统计或表格冷备份 | AnkiConnect 单向全量拉取 → 导出带时间戳的只读 `.xlsx`/`.csv`（支持指定目录，缺省读取配置默认目录） | 纯下游产物，永不反向导入 |

### 1.2 三端职责硬切割（严禁越界开发）

| 载体 | V1 / V1.1 / V1.2 唯一职责 | 明确排除（严禁开发） |
| :--- | :--- | :--- |
| **进料源（Excel / CSV / 纯文本）** | 轻量生词投递口（仅读取词头、可选语种与备注） | **严禁回写 Excel**、不做 OneDrive 文件锁检测、不做 `.bak` 备份轮转 |
| **AnkiLoom 本地工作台** | **单屏全视口聚焦消费待审队列**：左栏队列轨道（状态圆点、折叠、秒回与清理跳过）、中栏核心装配台（听音、选例句、微调释义、按需分模块补充/回退、无原声例句 TTS 试听）、右栏常驻原词典排版（支持配套 CSS/JS）与 Anki 实景预览（支持自定义模板与日/夜间卡面）、明暗主题切换，以及右侧滑出式配置抽屉 | **严禁开发**：多页路由、独立列表管理页、多条件筛选器、历史审计页、统计图表、独立配置路由页（设置功能严格限定在右侧滑出抽屉内） |
| **Anki（桌面 + 移动）** | 唯一长期数据库、复习期补充笔记/词源、FSRS 调度与跨端同步 | 不做内置 SRS 复习端、不魔改 AnkiWeb、不自建同步服务 |

### 1.3 V2 架构预留（V1.x 仅保持抽象命名，不实现功能）

内部流转对象统一命名为领域无关的 `CardProposal`，底层词典查询与提案引擎保持独立 Service 边界，以便 V2 低成本挂载“非语言笔记 LLM 拆卡插件”或封装为 MCP Server。

---

## 2. 技术栈与运行时约束（Tech Stack & Runtime）

* **后端**：Python 3.13+（强制 `uv` 管理项目沙箱）、FastAPI、Pydantic v2、`ruamel.yaml`（保注释配置读写与原子落盘）、`openpyxl`（仅用于进料只读解析与快照导出）、`edge-tts`（默认 TTS 兜底）、SQLite。
* **前端**：Vite + React + Tailwind CSS v4（支持类切换深/浅色主题），构建为纯静态产物（`dist/`）后**直接由 FastAPI 静态托管**。运行时单进程、单端口，零跨域与双服务部署负担，**严禁引入前端多页面路由**。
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
  pos: "n."                           # V1.4 可选独立词性字段（AnkiLoom_Basic 零改动，自定义模板可映射）
  definition: "n. 纪录；唱片"
  example_text: "She broke the world record in 2024."
  example_translation: "她在 2024 年打破了世界纪录。"
  example_audio_uri: "mdd://ldoce6/ex_88421.mp3"
  extra:                              # 语种扩展或声明式 editable_extra_fields（如 notes / etymology）
    pitch_accent: null

candidates:                           # 候选池（多源并集去重，仅用于工作台试听与点选）
  pronunciations:
    - system: "ipa"                   # ipa | pitch_accent | kana | pinyin | other
      variant: "uk"
      value: "/ˈrek.ɔːd/"
      audio_uri: "mdd://oald9/record__gb_1.mp3"
      source: "oald9"
      source_dict: "oald9"            # 词典 ID（V1.1+ 必填）
      source_label: "牛津高阶 9"       # 展示名（V1.1+ 必填）
  definitions: ["n. 纪录；唱片"]       # 向后兼容纯文本释义列表
  definition_items:                   # V1.2/V1.3/V1.4 带词性、双解拆分、sense_key 与来源元信息的释义候选列表
    - id: "def_1"
      text: "纪录 — the best achievement in a sport"
      pos: "n."
      original_text: "the best achievement in a sport"
      translation: "纪录"
      sense_key: "ldoce6:c1:s1"       # V1.4 可选义项-例句关联键（向下兼容旧缓存）
      source: "ldoce6"
      source_dict: "ldoce6"
      source_label: "朗文 6"
  examples:
    - id: "ex_1"
      text: "She broke the world record in 2024."
      translation: "她在 2024 年打破了世界纪录。"
      audio_uri: "mdd://ldoce6/ex_88421.mp3"
      sense_key: "ldoce6:c1:s1"       # V1.4 可选义项关联键，勾选义项时优先置顶并支持筛选
      source: "ldoce6"
      source_dict: "ldoce6"
      source_label: "朗文 6"
    - id: "ex_2"
      text: "Keep a record of all expenses."
      translation: "记录所有开支。"
      audio_uri: null                 # 选中时按配置自动触发 TTS 合成，并支持原地编辑试听
      source: "oald9"
      source_dict: "oald9"
      source_label: "牛津高阶 9"

raw_html_refs:                        # 逃生舱：按需拉取原词典 HTML 与配套静态资源
  - dict_id: "ldoce6"
    entry_key: "record"
available_on_demand_dicts:            # 当前语种已启用的 on_demand 补充词典按钮清单（保持精简 4 字段）
  - id: "etymonline"
    label: "词源词典"
    tier: "L2_CSS"
    triggered: false
parser_trace:
  tier_used: "L2_CSS"                 # L1_JSON | L2_CSS | L3_LLM
  cache_hit: true
  sources_used: ["oald9", "ldoce6"]   # 本次实际命中的词典 ID 列表
  pending_l3_dicts: []                # 待后台慢路径（SSE）补跑的 L3 词典 ID 列表
  on_demand_fields: {}                # V1.2 按词典记录的持久化已激活模块（pronunciations/definitions/examples）
```

### 3.3 虚拟媒体 URI 协议

严禁将 `.mdd` 全量解包落盘。审核阶段统一传递虚拟 URI，后端通过 `/api/media/stream?uri=...` 流式代理试听；仅在推送 Anki 时按二进制内容哈希命名并调用 `storeMediaFile` 幂等上传：

| URI 前缀 | 解析源 | 推送 Anki 时的确定性文件名 |
| :--- | :--- | :--- |
| `mdd://{dict_id}/{resource_path}` | 对应词典 SQLite 中的 MDD BLOB | `ankiloom_mdd_{md5前12位}.mp3`（`.spx`/`.aac` 按需转码，无 `ffmpeg` 时 `.aac` 保留 `.aac`） |
| `tts://{engine}/{voice}/{text_hash}` | 本地 TTS 缓存目录（未命中时即时合成） | `ankiloom_tts_{md5前12位}.mp3` |
| `local://{relative_path}` | 本地指定音频文件 | `ankiloom_loc_{md5前12位}.mp3` |
| `anki://{filename}` | Anki `collection.media` 现有音频（经 AnkiConnect `retrieveMediaFile` 流式试听，缺失不降级 TTS） | 原样透传 `{filename}`（不重复调用 `storeMediaFile`） |

---

## 4. 状态迁移矩阵（State Transition Matrix）

状态枚举：`PENDING`（待解析）→ `ENRICHED`（已备选、待审核）→ `APPROVED`（已审定、待推送）→ `SYNCED`（已推入 Anki）；以及 `SKIPPED`（跳过）、`ERROR`（异常）。

| 当前状态 | 触发事件 | 前置条件（Guard） | 系统动作 | 目标状态 | 失败回滚策略 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 外部进料 | `INTAKE_IMPORT` | `headword` 非空；**Anki 在线时**未命中「本地活跃队列（`PENDING`/`ENRICHED`/`APPROVED`）∪ Anki 实时 `findNotes`」（已在 Anki 删除的旧卡允许重导）；**Anki 离线时**须用户显式确认降级（`allow_offline_fallback=true`），方改用本地历史（含 `synced_headwords` 与 `SYNCED`）强行拦重 | 创建 `mode="create"` 提案写入 `workbench.db` | `PENDING` | 已存在词头自动跳过并汇总计数；Anki 离线且未确认降级时返回 `503 E-ANKI-OFF` 提醒先开启 Anki |
| Anki 旗标卡 | `PULL_FLAGGED` | AnkiConnect 在线，检索到带 `reloom_flag` 的卡片 | 读取词头与 `anki_note_id`，按 `anki.mappings.<lang>.fields` 反推字段名预填音标、释义、例句与原卡音频（`[sound:...]` → `anki://...`）；若例句与译文合并在同一字段则按模板分隔符拆分防复制追加，并记录 `extra.reloom_original` 快照，创建 `mode="reloom"` 提案 | `PENDING` | Anki 离线时提示 `E-ANKI-OFF` |
| `PENDING` | `RUN_ENRICH` | 存在对应 `lang` 的启用词源 | 按语种分组执行四步多源调度（`always` 并行池 → `fallback` 条件兜底 → 暴露 `on_demand` 清单），并集去重与字段级择优后按单词典配置指纹缓存至 `dict_cache.db` | `ENRICHED` | 无词典命中或个别索引缺失时记录告警，仍置 `ENRICHED` 允许手填或 AI 造句 |
| 任意活跃态 | `REAGGREGATE` | 配置热重载或显式触发 | 按最新配置重跑快路径聚合，更新候选池与按需列表，**严禁覆盖用户已手改的 `selected_fields`**，并广播 SSE | 保持原状态（`PENDING` 升 `ENRICHED`） | 不破坏已有 `selected_fields` |
| `ENRICHED` 等 | `ON_DEMAND_ENRICH` | 指定 `dict_id` 归属当前 `lang` 且 `enabled == true` | 单独解析该词典并按可选 `fields`（`pronunciations`/`definitions`/`examples`）增量追加候选与 `raw_html_refs`，持久化记录至 `on_demand_fields`，**严禁覆盖 `selected_fields`**，广播 SSE | 保持原状态 | 索引缺失或未命中时返回空新增列表并记录告警，不影响已有候选与表单 |
| `ENRICHED` 等 | `ON_DEMAND_REMOVE` | 提案存在该 `dict_id` 的按需补充数据 | 按可选 `fields` 持久化移除该词典贡献的对应模块候选；若所有模块均已移除则同步清理 `sources_used` / `raw_html_refs` 并重置 `triggered=false`，广播 SSE | 保持原状态 | 无副作用 |
| `ENRICHED` / 回看态 | `USER_APPROVE` | 必填映射字段非空；若选中无原生音频例句且开启 TTS，需合成就绪（`reloom` 未改动原卡例句时不强行覆盖为 TTS） | 锁定 `selected_fields` 与媒体 URI | `APPROVED` | 停留在原状态，前端高亮缺失项 |
| `ENRICHED` / 回看态 | `USER_SKIP` | 无 | 标记跳过（可随时从左栏队列轨道点回重审） | `SKIPPED` | 无副作用 |
| 非 `SYNCED` 态 | `QUEUE_DELETE / CLEAR_SKIPPED` | 单条删除或批量清理 `SKIPPED`（严禁批量删除 `SYNCED`） | 仅从 `proposals` 表移除队列项，**绝不触碰 `synced_headwords` 或 Anki** | 已移出队列 | 404/400 返回，不影响其余队列 |
| `APPROVED` | `PUSH_ANKI` | AnkiConnect 在线且目标卡组/模板存在 | 1. 哈希上传媒体；2. `create` 调 `addNote`；`reloom` 仅将 `reloom_updatable_fields` 传入 `updateNoteFields` 并自动清除返工旗标 | `SYNCED` | 保持 `APPROVED` 留存本地队列等待补推；记录失败原因 |
| 任意状态 | `EXPORT_SNAPSHOT` | AnkiConnect 在线 | 单向拉取指定牌组全量笔记，按请求目录或默认配置目录写出 `anki_snapshot_{YYYYMMDD_HHMM}.xlsx` | 不影响队列状态 | 报错提示，不影响本地数据库 |

---

## 5. 分层多源词典引擎、声明式 YAML 变换与管理 API（V1.1 / V1.2）

### 5.1 词典架构：无损原始索引 + 声明式配置封板 + 配置指纹缓存

1. **Raw Layer（只读索引层）**：通过 CLI 命令 `ankiloom dict import-jsonl` / `ankiloom index` 将 `.mdx`/`.mdd`（流式低内存，支持多卷 `.mdd` 选择性挂载）或符合 `docs/JSONL_SCHEMA.md` 的标准 L1 `.jsonl`/`.ndjson`（逐行 Pydantic 强校验、`headword` + `aliases` 双索引落库）转为本地只读 SQLite KV 库（保留原始数据、记录跳转/别名映射、索引音频 BLOB），**不做全量 HTML 清洗**。
2. **Canonical Layer（三层降本提取 + 声明式 YAML 通用原语）**：
   * **L1（标准 JSONL 契约）**：直读符合 `AnkiLoom Standard JSONL v1`（`docs/JSONL_SCHEMA.md`）的规范词条（不再在运行时猜测第三方非标准方言），在逃生舱返回时由后端即时渲染为语义化纯 HTML（含词头、标签、音标、按词性分组释义与例句、`notes` 及默认折叠的原始 JSON）。
   * **L2（配置驱动 CSS + `field_transforms` 封板）**：主力版权 MDX 通过 YAML CSS 选择器提取音标、释义、例句及绑定音频；**严禁在解析器代码中为特定词典编写特判补丁**，所有词典 DOM 怪癖（如日语多选择器合并、伪元素 `/` 符号补全、多词性子块音标继承）均由用户通过 `field_transforms` 通用原语在 `config.local.yaml` 中自助声明：
     * `multi_match: "split" | "join"` + `join_with`：控制同一 scope 内多节点命中是拆分为多条候选还是合并为一个值；
     * `inherit_previous: true | false`：同词条后续 `entry_head` 子块仅有音频而无独立音标时，自动继承最近有效音标，避免退化为空值；
     * `regex_rules: [{ pattern, replace }]`：按序执行标准正则清洗/前后缀补全（Pydantic 校验期预编译，非法正则即拒绝保存）。
     * 同 scope 内多音标与多音频数量一致时按顺位 1:1 配对。
   * **L3（正则保音频 + LLM 洗文本）**：老旧复杂 MDX 先用正则提取真实 `sound://` 白名单，再将精简纯文本交由小模型按 JSON Schema 结构化提取并永久缓存。
3. **配置指纹派生缓存键（V1.2）**：
   * `dict_cache.db` 按 `(dict_id, headword_norm, effective_cache_version)` 独立持久化，其中 `effective_cache_version` 由 `parser_version` 与 `(tier, selectors, field_transforms, regex_preserve_audio)` 的短 SHA-256 哈希共同构成。
   * 用户修改某本词典的选择器或正则规则并热重载时，**严禁清空 `dict_cache.db`**——仅改动词典自动失效旧缓存，其余词典 100% 复用缓存；前端配合 `?reaggregate=true` 立即刷新当前词条候选池。

### 5.2 分语种多源四步调度与聚合规则

查询词条 `(lang, headword)` 时，引擎严格按四步执行，**禁止命中单本后短路终止**：

| 阶段 | 筛选条件 | 执行策略 | 响应链路 |
| :--- | :--- | :--- | :--- |
| **1. 语种路由** | `source.enabled == true` 且归属当前 `lang` | 隔离其他语种词典，跨语种词典通过配置显式挂载至对应语种组；SQLite 缺失时告警跳过，不阻塞同语种其他词典 | 内存过滤 |
| **2. `always` 并行池** | `trigger_mode == "always"` | 所有 L1/L2 词典并发查本地 SQLite；若存在未命中缓存的 `always` L3 词典，记入 `pending_l3_dicts` 转入异步慢路径防阻塞 | L1/L2 走快路径（小于 50ms 上屏）；L3 走 SSE 慢路径补位 |
| **3. `fallback` 条件兜底** | `trigger_mode == "fallback"` | 待 `always` 池完成后检查 `fallback_when`（支持 `ipa_empty`、`word_audio_empty`、`definition_empty`、`examples_empty`），任一满足则按配置顺序触发 | L1/L2 立即合并；未缓存 L3 记入 `pending_l3_dicts` 走 SSE 推入前端 |
| **4. `on_demand` 手动触发与撤回** | `trigger_mode == "on_demand"` | 默认跳过，向前端返回可点选的补充词典清单；用户可一键全量或按 `pronunciations`/`definitions`/`examples` 单模块触发补充，再次点击可持久化撤回 | 单次请求返回并广播 SSE |

**候选池并集去重、排序与字段择优规则**：
* **候选池（`candidates`）并集与去重**：
  * 每条 `pronunciation`、`definition_item` 和 `example` 必须携带 `source_dict`（词典 ID）与 `source_label`（展示名）。
  * **例句去重规则**：对例句做小写化、去首尾空白及标点归一化后比对。若多本词典出现相同例句，**优先保留自带 `audio_uri` 的条目**；若均有或均无音频，则保留在 `field_priority.examples` 中顺位更高的词典条目（若胜出方缺翻译而落败方有翻译，可补全翻译）。
  * **例句排序规则**：支持在语种级配置 `example_sort_mode: "by_priority" | "interleave"`（默认 `by_priority` 保持词典顺位与单典内原生音频优先；`interleave` 按词典来源 Round-Robin 穿插混排），前端同时提供「混合排序 / 按词典分组」实时切换。
* **默认预填（`selected_fields`）字段级择优**：
  * `ipa`、`word_audio_uri`、`definition`、`example_text` 四个槽位各自独立按 `field_priority` 瀑布流取首个非空命中值（不覆盖已存在的人工编辑）。

### 5.3 `config.local.yaml` 核心契约（V1.6，延续分语种结构，废弃 V1 扁平格式）

> **兼容与废弃说明**：V1 扁平字段 `dictionaries.sources` 与 `dictionaries.priority_by_lang` 已彻底废弃，遇旧键返回 Schema 校验错误；V1.6 默认 `anki.delivery_mode: "hybrid"`，新增 `storage.anki_schema_cache_dir`、`storage.dict_dir`，向下兼容 V1.1–V1.5 合法配置。

```yaml
version: "1.6"

storage:
  default_intake_path: null
  intake_sheet_name: null
  dict_dir: "./my_dicts"                        # V1.6 由 `ankiloom setup` 自动记录的词典根目录
  snapshot_export_dir: "./data/snapshots"
  apkg_export_dir: "./data/exports"
  anki_schema_cache_dir: "./data/anki_schema"   # V1.6 真实 Anki 模板自动缓存与 anki-schema 固化目录
  sqlite_state_db: "./data/workbench.db"
  sqlite_dict_cache_db: "./data/dict_cache.db"
  tts_cache_dir: "./data/tts_cache"
  local_media_dir: "./data/media"

runtime:
  default_lang: "en"
  prefetch_window: 3
  background_concurrency: 2
  host: "127.0.0.1"
  port: 8766

auth:
  api_token: "${ANKILOOM_API_TOKEN:-}"
  cookie_max_age_days: 30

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
      warmup_on_startup: false
      extra_body:
        keep_alive: "20m"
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
    example_sort_mode: "interleave"             # by_priority（默认）| interleave（多词典轮询混排）
    sources:
      - id: "en_learner"
        label: "双解学习词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"
        raw_sqlite_path: "./data/dicts/en_learner.sqlite"
        assets_dir: "./my_dicts/en/en_learner"  # 可选：逃生舱加载配套 CSS/JS/图片资源
        css_files: []
        js_files: []
        parser_version: "1.0.0"
        selectors: { ... }
        field_transforms:
          ipa:
            multi_match: "split"
            join_with: " "
            inherit_previous: true
            exclude_selectors: []
            regex_rules: []
      - id: "en_pron_guide"
        label: "专项发音词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "on_demand"
        raw_sqlite_path: "./data/dicts/en_pron_guide.sqlite"
        selectors: { ... }
        field_transforms:
          ipa:
            inherit_previous: true
            regex_rules:
              - pattern: "^(?!/)(.+?)(?<!/)$"
                replace: "/\\1/"
    field_priority:
      ipa: ["en_pron_guide", "en_learner"]
      word_audio: ["en_pron_guide", "en_learner"]
      definition: ["en_learner"]
      examples: ["en_learner"]
  ja:
    sources: []
    field_priority:
      ipa: []
      word_audio: []
      definition: []
      examples: []

anki:
  delivery_mode: "hybrid"                       # V1.6 默认 hybrid（在线直推、离线 APKG）| ankiconnect | apkg
  apkg_history_limit: 20
  connect_url: "http://127.0.0.1:8765"
  api_version: 6
  reloom_flag: 2
  auto_provision: true
  mappings:
    en:
      deck: "AnkiLoom::EN"
      note_type: "AnkiLoom_Basic"
      dedup_field: "Word"
      dedup_mode: "strict"                      # strict（默认）| warn（允许一词多卡并提示）| off
      tags: ["ankiloom", "lang::en"]
      fields:
        Word: "{{ selected_fields.headword }}"
        IPA: "{{ selected_fields.ipa }}"
        WordAudio: "{{ selected_fields.word_audio_uri | to_anki_sound }}"
        POS: "{{ selected_fields.pos }}"
        Meaning: "{{ selected_fields.definition }}"
        Sentence: "{{ selected_fields.example_text }}"
        SentenceTrans: "{{ selected_fields.example_translation }}"
        SentenceAudio: "{{ selected_fields.example_audio_uri | to_anki_sound }}"
        Notes: "{{ selected_fields.extra.notes or raw_row.notes or proposal.context_hint or '' }}"
        Extra: "{{ selected_fields.extra.extra or raw_row.extra or '' }}"
        ID: "{{ proposal.proposal_id }}"
      reloom_updatable_fields:
        - "IPA"
        - "WordAudio"
        - "POS"
        - "Meaning"
        - "Sentence"
        - "SentenceTrans"
        - "SentenceAudio"
      # schema_file: "./data/anki_schema/my_note.json"
      # preview: { card_name: "Recognition", front_file: "...", back_file: "...", css_file: "..." }
```

### 5.4 V1.1 / V1.2 管理、重聚合、按需撤回、资源代理与预览 API 契约（FastAPI）

| 方法与路径 | 用途 | 关键行为与返回契约 |
| :--- | :--- | :--- |
| `GET /api/proposals/{id}?reaggregate=true` / `POST /api/proposals/{id}/reaggregate` | 快路径查询与配置热重载重聚合（V1.2） | 当 `reaggregate=true` 或调用 `POST /reaggregate` 时，按最新热重载配置重跑快路径 L1/L2 聚合刷新候选池与 `raw_html_refs`，**严禁覆盖人工编辑过的 `selected_fields`**，并广播 SSE |
| `POST /api/proposals/{id}/clone` | 同词头拆新卡（V1.3） | 复用已缓存的候选池与 `raw_html_refs` 秒级生成新 `CREATE` 提案（`status=ENRICHED`、`allow_duplicate_push=true`，默认清空释义/例句选中态便于选第二义项），支持一词多卡 |
| `DELETE /api/proposals/{id}` / `DELETE /api/proposals?status=SKIPPED` | 队列单条删除与批量清理跳过（V1.2） | 仅从 `proposals` 表移除队列项（拒绝批量删除 `SYNCED`），**严禁删除 `synced_headwords` 或触碰 Anki** |
| `POST /api/proposals/{id}/enrich/{dict_id}` | 触发单本 `on_demand` 词典补充（V1.1/V1.2） | 支持可选请求体 `{ fields?: ["pronunciations", "definitions", "examples"] }`（缺省全量）；增量合并候选池并持久化记录 `on_demand_fields`，**严禁覆盖 `selected_fields`**，广播 SSE |
| `DELETE /api/proposals/{id}/enrich/{dict_id}` | 持久化撤回 `on_demand` 词典补充（V1.2） | 支持可选 `?fields=...` 移除对应模块候选；若全部模块均移除则清理 `sources_used` 与 `raw_html_refs` 并重置 `triggered=false`，广播 SSE |
| `PATCH /api/proposals/{id}` | 更新选中装配字段与候选回写（V1/V1.2） | 支持更新 `ipa`/`word_audio_uri`/`definition`/`example_*`；V1.2 新增可选 `update_candidate_id` 在编辑无原声例句后同步回写候选池文本/译文/音频 URI |
| `POST /api/tts/preview` | 正式 TTS 试听合成接口（V1.2） | 接收 `{ text, lang, voice? }`，即时合成并缓存 MP3，返回 `{ audio_uri, voice, stream_url }` |
| `GET /api/proposals/{id}/raw-html` & `GET /api/dicts/{dict_id}/assets/{asset_path:path}` | 原词典 HTML 与配套 CSS/JS/图片安全代理（V1.2） | `/raw-html` 附带每本词典的 `asset_base_url`、`css_urls`、`js_urls`；`/assets/{path}` 严防路径穿越（`is_relative_to`）并支持回退查询 SQLite `media` 表 |
| `GET /api/anki/preview-template?lang=...` & `POST /api/proposals/{id}/preview-fields` | 自定义 Anki 实景预览模板与字段渲染（V1.2） | 按「YAML `preview` → AnkiConnect `modelTemplates`/`modelStyling`（2s 超时）→ 内置 `AnkiLoom_Basic`」三级解析返回模板与 CSS；`/preview-fields` 通过 `AnkiFieldMapper` 实时渲染当前编辑态字段（不上传媒体） |
| `POST /api/snapshot/export` | 导出 Anki 资产快照（V1/V1.2） | 支持可选请求体 `{ export_dir?, decks? }`，缺省回退 `config.storage.snapshot_export_dir` |
| `GET /api/config` & `PUT /api/config` | 抽屉 Tab 1 结构化配置读写（V1.1/V1.2） | `GET` 脱敏 `api_key` 并暴露 `storage.snapshot_export_dir`；`PUT` 经 `ruamel.yaml` round-trip 保注释合并（完整保留 `field_transforms`/`assets_dir`/`example_sort_mode` 且绝不覆写 `api_key`）、原子落盘并热重载（不清空 `dict_cache.db`） |
| `GET /api/config/raw` & `PUT /api/config/raw` | 抽屉 Tab 2 原始 YAML 校验保存（V1.1） | 执行 `ruamel.yaml` 语法解析 + Pydantic Schema 强校验（含 `field_transforms.regex_rules` 正则编译校验）；失败返回 `422`（`E-CFG-YAML | E-CFG-SCHEMA`）绝不写盘，成功原子落盘并热重载 |
| `POST /api/health/check` | 一键连通性自检（V1.1） | 并发探测（单项 3s 超时）AnkiConnect、TTS、各 LLM Provider 与各启用词典 SQLite 可读性 |

### 5.5 CLI 诊断工具链与 AI 适配闭环契约（V1.2+）

为降低配置驱动门槛并同时服务普通网页对话用户与 AI Coding Agent，CLI 提供以下只读探测、保结构瘦身与确定性验收接口（均通过 `uv run ankiloom <cmd>` 执行）：

| CLI 子命令 | 用途 | 核心契约与边界 |
| :--- | :--- | :--- |
| `dict import-jsonl <path> --dict-id <id> [--mount]` | 标准 JSONL 校验入库与挂载 | 逐行 Pydantic 校验 `StandardJsonlEntry`，错行记行号跳过不中断整批，原子写盘 `entries` + `links`（`aliases` 索引），可选 `--mount` 保注释写入 `config.local.yaml` |
| `inspect-dict <path> [--json]` | 建库前词典兼容性预检 | 仅读头信息、键索引与首个记录块压缩标志（绝不全量解压记录块），输出 MDict 版本/编码/加密/压缩（拦截 LZO/DRM）、多卷 `.mdd` 扩展名分布（识别纯图大卷并建议 `--mdd`）及 `ffmpeg` 需求；对 `.jsonl` 执行标准 JSONL 契约逐行校验 |
| `index <mdx\|jsonl> --out <sqlite> [--mdd ... \| --no-mdd]` | 构建只读 Raw Layer 索引 | 自动识别 `.jsonl`/`.ndjson` 走标准 `import_jsonl_to_sqlite`，`.mdx`/`.mdd` 走流式 `build_raw_sqlite` |
| `dump-raw <sqlite> <headword> [--compact] [--max-chars 4500] [-o <path>]` | 导出纯净原始 HTML | 唯一可信的选择器编写输入源；`--compact` 剥离 `<script>`/`<style>`/base64 并折叠同签名重复兄弟节点（保留首个含 `sound://` 节点），100% 保留标签/类名/`sound://` 结构 |
| `ai-brief <sqlite> --id <id> --lang <lang> [--label ...] [--role ...] [--word ...] [-o ./data/ai_brief_<id>.txt]` | 一键生成网页 AI 提示词包 | 全库跨步抽样（过滤缩写，`ja`/`zh`/`ko` 优先 CJK/假名，偏好含 `sound://` 的 1.5–14 KB 词条）+ DOM 瘦身 + 内置 1-Shot 范例与严格 YAML 输出模板，输出 ~10–12 KB 文件至 `.gitignore` 保护的 `./data/` |
| `test-parse <dict_id> <words...> [-c cfg] [--lang] [--json]` | 确定性解析与音频验收 | 运行真实 `RawDictStore` + `L1`/`L2` 解析器，按 `entry_head`/`sense_block`/`example_block` 层次作用域统计 `selector_hits`（准确兼容 `:scope >`），并逐条校验 `mdd://` 音频在 SQLite `media` 表中的真实存在性（`mdd_exists`） |
| `inspect-anki [-c cfg] [--model <NoteType>] [--export-schema <json>] [--json]` | 只读探查本机 Anki 结构 | 经 AnkiConnect 拉取 `deckNames`、`modelNames`、`modelFieldNames` 与 `modelTemplates` 模板名（标注首字段），支持复用 `ModelSchemaResolver` 导出 schema JSON |

### 5.6 V1.6 智能输出通道（`DeliveryStateService`）、统一 `ModelSchemaResolver` 与快捷 CLI 契约

1. **`DeliveryStateService`（`src/ankiloom/anki/delivery.py`）**：
   * 仅基于服务端探测 AnkiConnect 可达性判定通道（不依赖浏览器 UA），内置 `asyncio.Lock` 防并发探测风暴与 10s TTL 缓存（支持 `force=True` 强刷、`invalidate()` 热重载清空）。
   * 追踪 `mode_source: "env" | "yaml" | "default"`（`os.environ > config.local.yaml > 内置默认 hybrid`）；`PUT /api/config` 不再修改 `anki.delivery_mode`（返回 warning），前端设置抽屉以只读状态卡展示。
   * 能力矩阵：`apkg` 模式零探测且禁用直推/Re-loom/快照（`400 E-MODE-UNSUPPORTED`）；`ankiconnect` 模式离线保持 503 拦停；`hybrid` 模式在线走 `ankiconnect`（同时提供次要 APKG 入口），离线自动切为 `apkg`（隐藏直推/Re-loom/快照或返 `503 E-ANKI-OFF` 提示已切 APKG，进料自动按本地历史去重且不返 503）。
   * 前端 `useDeliveryChannel` 仅在 `hybrid` 模式启用：页面可见时每 30 秒轮询 `/api/anki/status?force=true`，并在 `focus`/`visibilitychange` 时立即重探，通道切换时弹出单次 toast。
2. **`ModelSchemaResolver`（`src/ankiloom/anki/model_schema.py`）**：
   * 统一服务 `GET /api/anki/preview-template`、`ApkgExporter` 与 CLI（`inspect-anki --export-schema` / `anki-schema`），彻底消除模板解析分叉与 `.apkg` 导入克隆模板问题。
   * `AnkiLoom_Basic` 始终使用内置 11 字段契约与固定 `ANKILOOM_BASIC_MODEL_ID`（不探测 Anki）。
   * 自定义 `note_type` 区分两套严格优先级：
     * `purpose="preview"`：`mapping.preview` → `schema_file` → AnkiConnect 实时拉取 → `data/anki_schema/<slug>.json` 缓存 → 字段感知回退；
     * `purpose="export"`：`schema_file` → AnkiConnect 实时拉取 → `data/anki_schema/<slug>.json` 缓存 → `mapping.preview` + 稳定哈希 ID → 字段感知回退 + 稳定哈希 ID。**拿到了真实 `model_id` 时严禁混用简化 `preview` 卡面**。
   * 实时拉取成功后原子写入 `data/anki_schema/<slug>.json`（同目录临时文件 `fsync` + `os.replace`），内存缓存保留 60s，`reload_config` 仅清内存缓存不删磁盘缓存与 `dict_cache.db`。
3. **傻瓜化 CLI 快捷命令（保留全部旧命令作为高级命令）**：
   * `setup "<词典目录>" [--lang] [--reindex]`、`start [--port] [--host] [--rebuild | --no-build]`、`doctor [--json]`、`adapt <dict_id>`、`check <dict_id> [词...]`、`anki-schema [--lang]`；所有写盘均复用 `ConfigManager` 保注释原子写入，写目标严格锁定 `config.local.yaml`。

---

## 6. 极简单屏三栏响应式工作台、主题切换与键盘流契约（V1.2 UI）

前端采用**无路由单屏全视口设计**（`100vw × 100vh`，各栏内部独立滚动，杜绝整页滚动），支持全局**浅色 / 深色主题模式切换**（持久化至 `localStorage`），按视口宽度提供三档平滑响应式降级：

| 视口断点 | 布局形态 | 左栏（队列轨道） | 中栏（核心装配台） | 右栏（常驻参考与预览） |
| :--- | :--- | :--- | :--- | :--- |
| **`≥ 1440px`（宽屏）** | 三栏全开 | 常驻约 `20%`，支持点击按钮或按 `Q` 折叠 | 约 `48%`（`flex-1`） | 常驻约 `32%`（`min-[1440px]:w-[32%]`），支持按 `R` 折叠 |
| **`1024px – 1439px`（中屏）** | 双栏 + 左抽屉 | 默认隐藏，顶栏按钮或按 `Q` 滑出左侧抽屉 | `flex-1` | 默认常驻约 `38%` |
| **`< 1024px`（窄屏）** | 触控单列 + 双抽屉 | 默认隐藏，顶栏按钮呼出左侧抽屉 | 全宽单列，零横向溢出 | 默认隐藏，顶栏按钮呼出右侧抽屉 |

### 6.1 界面模块契约

1. **顶部极简操作条（高度 48px）**：
   * 左侧：左队列呼出按钮（中/窄屏或宽屏折叠时显示，带待审计数与 `Q` 提示）、模式标签（`新词入库` / `旧卡返工`）、进度计数、AnkiConnect 状态灯。
   * 右侧：`导入/粘贴`、`拉取返工旗标`、`推送至 Anki`（含待推计数）、`导出快照`（弹出轻量目录确认浮层，预填 `storage.snapshot_export_dir`）、右栏呼出按钮（窄屏或收起时显示）、**深/浅色主题切换按钮**、**齿轮设置按钮**。
2. **左栏：队列轨道（Queue Rail）**：
   * 展示当前批次全部非 `SYNCED` 词条、多段进度条与状态圆点（`预热中` / `待审` / `已过` / `跳过` / `异常`）。
   * 支持点击或按 `↑` / `↓` 秒回任意词条（含已过/已跳过状态）微调重审；提供宽屏折叠按钮、「隐藏已跳过 / 显示已跳过」、一键「清理跳过」及单条悬停删除按钮。
3. **中栏：核心装配台（Review Stage）**：
   * 词头 + 紧凑**行内 IPA 微调框** + **双主题高对比度彩色来源徽标**的聚合音标/口音胶囊（同词典共用同一 IPA 的英/美音频合并为单枚带 `UK/US 🔊` 按钮胶囊，点击 IPA 文本仅切音标、点击口音按钮切音并试听，兼容无音频纯文本音标；`reloom` 模式首位展示「原卡 · 保持原样」胶囊，支持试听原卡音频与一键切回）+ 单词发音播放。
   * **醒目可回退按需补充栏**：置于词头卡片下方，仅针对词典实际设为 `on_demand` 的模块（`on_demand_available_fields`）展示一键总开关与「音 / 释 / 例」独立开关，点击一次持久化补充，再次点击持久化撤回且不误删混合模式词典的 `always` 模块。
   * **加高释义微调框 + 默认折叠结构化义项装配器（V1.3）**：`textarea`（`rows={5}`，支持垂直拖拽调整）上方提供**默认折叠**的「结构化义项候选」条；展开后按词典来源、词性（POS）筛选，支持「双解 / 仅译文 / 仅原释」三态切换、勾选组装、拖拽排序与单条插入，单视图上限 12 条（超量截断并引导至右侧原词典逃生舱）。
   * **轻量一词多卡与拆新卡（V1.3）**：词头操作栏提供「拆新卡」按钮，默认复用缓存将同词头新卡插入队列紧随当前词后；当 Anki 已有同词头卡片（`warn` 模式）或本批存在多张同词头卡时，审卡区与队列轨道同步展示轻量计数提示与多卡角标。
   * 编号 `1` 到 `5` 的候选例句卡片：支持默认多词典「混合排序」与「按词典分组」一键切换；多页翻页按钮显式展示 `[` / `]` 键帽（同时支持 `←` / `→` 方向键）；`reloom` 模式顶部展示「原卡例句 · 保持原样」卡片（区分原卡音频/无音频），切选新例句后仍可一键「恢复原卡例句」；对非原生音频例句提供内联「编辑 / 试听 TTS」面板，可修改句文/译文并切换 TTS 音色即时合成试听与应用。
4. **右栏：常驻参考与预览（Reference & Preview Pane）**：
   * **Tab 1：原词典排版** — 多词典来源渲染为独立可折叠手风琴卡片（支持「全部展开/折叠」），沙箱 `<iframe>`（`sandbox="allow-scripts"`）加载配套 CSS/JS 与深浅阅读基线样式，并经 `postMessage` 支持点击 `sound://` 试听原词典发音。
   * **Tab 2：Anki 实景预览** — 可折叠的**正面（Front）**与**背面（Back）**实时卡片预览，支持「日间卡面 / 夜间卡面」切换与卡片内音频试听；自动展示用户自定义配置模板、AnkiConnect 拉取模板或内置 `AnkiLoom_Basic`。
5. **右侧滑出式配置抽屉（Settings Drawer，宽度 480px–560px，半透明遮罩）**：
   * **Tab 1（快捷配置与自检）**：一键连通性自检、分语种词典开关/拖拽重排/触发模式切换、模型路由与 TTS 音色切换、保存并热重载（自动触发当前词条重聚合）。
   * **Tab 2（高级 YAML）**：等宽字体纯文本编辑框（拦截 `Tab` 插入 2 空格）、「重新读取」按钮（带加载旋转与时间戳成功确认反馈）、「校验并保存」精确 422 行列/字段错误展示。

### 6.2 全键盘流契约

焦点位于输入框内时自动屏蔽单字母/数字/方向键快捷键；**配置抽屉、进料浮层或快照导出浮层打开期间全局挂起所有审核区快捷键**，`Esc` 始终优先响应：

| 快捷键 | 触发行为 |
| :--- | :--- |
| `1` 到 `5` | 选中当前页对应序号的候选例句并立即自动试听（无原生录音时触发即时 TTS 合成） |
| `[` / `]` 或 `←` / `→` | 候选例句多页前后翻页 |
| `↑` / `↓` | 在左栏队列轨道中切换上一词 / 下一词（秒回改错或微调） |
| `Space` | 重播当前例句音频；未选例句时重播单词发音 |
| `W` | 重播单词发音 |
| `R` | 展开 / 切换至 / 收起右侧「原词典排版」栏 |
| `P` | 展开 / 切换至右侧「Anki 实景预览」Tab |
| `Q` | 折叠 / 展开左侧队列轨道（全断点生效） |
| `G` | 触发慢路径 LLM 现编 3 条贴合 `context_hint` 的候选例句（SSE 局部补位） |
| `Enter` / `Cmd+Enter` | 确认当前卡片（置为 `APPROVED`）并自动切入下一待审词（`Cmd/Ctrl+Enter` 无浮层遮挡时全局生效） |
| `S` | 跳过当前词（置为 `SKIPPED`）并切入下一待审词 |
| `Esc` | 依次关闭：配置抽屉 → 进料浮层 → 快照导出浮层 → 中/窄屏左侧队列抽屉 → 窄屏右侧参考抽屉 → 失焦当前输入框 |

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
   * 慢路径（`GET /api/proposals/{id}/stream`）通过 SSE 异步推送 L3 提取结果、AI 造句、按需词典补充/撤回、热重载重聚合或实时 TTS 就绪事件，前端局部无刷新渲染。

---

## 8. 异常兜底与防呆规则（Exception Matrix）

| 错误码 / 场景 | 触发场景 | 强制处理与兜底策略 |
| :--- | :--- | :--- |
| `E-INTAKE-DUP` | 进料词头命中重复校验（Anki 在线时为「本地活跃队列 ∪ Anki 实时牌组」；Anki 离线确认降级后为「本地活跃队列 ∪ 保留的本地已同步历史」） | 自动过滤跳过，导入结束时弹出摘要提示（离线降级时额外标注按本地历史去重） |
| `E-MDX-LINK` | `@@@LINK=` 跳转存在死链或超过 3 跳循环引用 | 维护 `visited` 集合终止环路，回退词干还原模糊检索并展示相近词头 |
| `E-MDD-MISS` | HTML 引用的音频在 `.mdd` 缺失或为 `.spx` 格式 | 缺失则置空并自动回退 TTS；`.spx` 有 `ffmpeg` 则转码 MP3 缓存，缺失 `ffmpeg` 走 `E-MDD-MISS` 降级 TTS（原始 ADTS `.aac` 缺失 `ffmpeg` 时按 `audio/aac` 安全透传） |
| `E-LLM-FMT` / `E-LLM-REQ` | 模型输出含思考标签/冗余文本/非法 JSON，或上游鉴权、连接、超时失败 | 解析前清洗思考标签、零宽字符、代码围栏、冗余解释与外层尾随逗号；格式错最多带错重试 2 次，L3 失败降级纯文本并展开 `raw_html`，AI 造句接口返回结构化 JSON，前端兜底非 JSON 错误响应 |
| `E-LLM-URI` | LLM 幻觉篡改或伪造 `mdd://` 路径 | 强制比对正则预抽取白名单，**无条件丢弃**非法路径并记录告警日志 |
| `E-ANKI-OFF` | 进料查重、推送、拉旗标或拉取自定义 Anki 模板时桌面 Anki 未启动 | 顶栏亮黄灯提示；进料时默认 `503` 拦停并允许显式确认离线降级；推送时已审卡片安全保留在本地队列；实景预览模板自动降级至 YAML `preview` 或内置 `AnkiLoom_Basic` |
| `E-ANKI-404` | Re-loom 更新时对应 `anki_note_id` 已被手动删除 | 中止单条更新并标红，前端提供“转为新卡重建”或“跳过”选项 |
| `E-ANKI-DUP` | `addNote` 时 Anki 仍报首字段重复 | 反查已有 Note ID，交由用户选择“跳过”或“仅更新白名单字段” |
| `E-CFG-YAML` / `E-CFG-SCHEMA` | 抽屉 Tab 2 提交语法错误、缺失必填项、非法 `field_transforms.regex_rules` 正则或遗留 V1 扁平字段 | 后端返回 `422` 及精确行列号或字段路径，**绝不写入磁盘**，内存保持上一份合法配置；前端顶部红框展示错误并保留用户输入 |
| 逃生舱路径穿越 | 请求 `/api/dicts/{dict_id}/assets/..%2F...` 越权访问宿主机文件 | 严格执行 `is_relative_to(base_dir)` 与 `..` 拦截，返回 `403` 拒绝访问 |
| 热重载词典索引缺失 | 新启用或配置的某本词典 SQLite 路径不存在 | 允许保存配置，但在 `POST /api/health/check` 中标记该词典为 `error`；查词调度自动跳过缺失索引并记录告警，绝不阻塞同语种其他词典 |
| `on_demand` / `reaggregate` 合并冲突 | 用户修改表单后点击按需补充或触发配置重聚合 | 仅增量更新 `candidates` 与 `raw_html_refs`，**严禁覆盖用户已在输入框修改过的 `selected_fields`** |
| 浮层/抽屉打开时误触热键 | 配置抽屉、进料浮层或快照导出浮层打开期间按下审核区热键 | 前端快捷键监听器检查浮层开关状态，打开期间全局屏蔽审核区热键，仅响应 `Esc` 关闭 |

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
11. **声明式 `field_transforms` 与配置指纹自动缓存失效测试（V1.2）**：验证 `multi_match: join`、`regex_rules`（含非法正则 422 拦截）、`inherit_previous` 防空音标退化、多音标音频 1:1 配对、修改单本词典选择器不改 `parser_version` 即可失效该词典缓存且其余词典保持命中、`?reaggregate=true` 保护人工释义，以及 `example_sort_mode: interleave`。
12. **队列删除安全边界、持久化按需撤回与 TTS 预览测试（V1.2）**：验证 `DELETE /api/proposals/{id}` 与 `DELETE /api/proposals?status=SKIPPED` 不删除 `synced_headwords` 且拒绝批量删 `SYNCED`；验证 `POST/DELETE /api/proposals/{id}/enrich/{dict_id}` 按模块独立持久化增删并正确同步 `triggered` 状态；验证 `POST /api/tts/preview` 合成并流式返回音频。
13. **逃生舱配套资源代理、三级 Anki 模板预览与快照目录测试（V1.2）**：验证 `GET /api/dicts/{dict_id}/assets/{path}` 正常服务配套 CSS/JS、支持 MDD 回退并拦截路径穿越；验证 `/api/anki/preview-template` 按 YAML 配置 → AnkiConnect 实时拉取 → 内置 `AnkiLoom_Basic` 三级降级及 `/preview-fields` 实时渲染；验证 `POST /api/snapshot/export` 支持自定义 `export_dir` 与缺省回退。
14. **CLI 诊断闭环、保结构 DOM 瘦身与自定义模板 Re-loom 测试（V1.2+）**：验证 `inspect-dict`（`.mdx`/`.mdd`/`.jsonl`/`.sqlite`）、`index` 自动支持 `.jsonl`、`dump-raw --compact` 折叠重复兄弟节点且保留 `sound://`、`ai-brief` 全库跨步抽样（含日语 CJK 优先）与 1-Shot 提示词生成、`test-parse --json` 分层 `selector_hits` 与 `mdd_exists` 校验、`inspect-anki`（Mock AnkiConnect），以及自定义多字段 Anki 模板 Re-loom 自动反填映射字段且严格保护私有字段零覆盖。
15. **云端/移动端 `.apkg` 导出、随手投递 API、可选门禁与 UI 减负测试（V1.5）**：验证 `AnkiLoom_Basic` 11 字段规范（含 `POS`/`Extra`/`ID` 与固定 `model_id`、`Notes`/`Extra`/`ID` 排除出返工白名单）；验证 `delivery_mode: apkg` 零 AnkiConnect 调用、免 503 本地去重与禁用 Re-loom/Push/Snapshot（`400 E-MODE-UNSUPPORTED`）；验证纯标准库生成的 `.apkg` ZIP/SQLite/音频字节完整性与方案 A 历史批次裁剪重下；验证 `POST /api/intake/capture`（JSON/纯文本/假名自动识别/离线容错）与可选 `ANKILOOM_API_TOKEN` 鉴权（Bearer / `X-API-Key` / 签名 `HttpOnly` Cookie，配置接口绝不泄露明文口令）；验证前端静态构建产出 PWA 清单、顶栏溢出菜单、无重复模块按需开关及 `< 1024px` 底部拇指操作栏。
16. **智能 Hybrid 通道、统一 `ModelSchemaResolver` 与傻瓜化 CLI 测试（V1.6）**：验证 `DeliveryStateService` 3 模式 × 在线/离线矩阵、TTL 缓存与 `force`、`mode_source`（`env`/`yaml`/`default`）、`PUT /api/config` 忽略只读 `delivery_mode` 并返回 warning、`hybrid` 离线推卡 503 且导出/本地去重免 503 可用；验证 `ModelSchemaResolver` 预览/导出五层优先级、导出绝不将 `preview` 与真实 `model_id` 混用、实时拉取原子写盘并离线命中缓存、`apkg` 模式与 `AnkiLoom_Basic` 零探测、`hybrid` 在线导出 `.apkg` 与真实自定义模板 `model_id`/字段顺序一致；验证 `setup` 幂等性/语种子目录/保注释/不写模板、`adapt`/`check` ID 反查、`start` 构建路径判定、`doctor --json` 与 `anki-schema` 固化回写。
