# 完整配置参数手册（`config.local.yaml`）

AnkiLoom 的全部能力（存储路径、输出通道、安全门禁、多语种多词典调度、LLM/TTS 路由、Anki 模板映射）均由 YAML 配置驱动。

> **建议起点**：运行 `uv run ankiloom setup "<词典目录>"` 自动生成 `config.local.yaml` 与 `.env`，或手动复制 [config.template.yaml](../config.template.yaml) 与 [.env.example](../.env.example)（两者均已被 `.gitignore` 严格忽略）。

---

## 1. 配置加载优先级、环境变量与热重载

### 配置文件定位顺序
1. 命令行 `--config / -c "<path>"`
2. 环境变量 `ANKILOOM_CONFIG`
3. 当前工作目录 `./config.local.yaml`
4. 当前工作目录 `./config.template.yaml`（**仅只读回退**；网页抽屉或 CLI 保存时写目标严格锁定 `./config.local.yaml`，绝不覆写模板）
5. 内置零配置默认值（默认 `hybrid` 模式、`AnkiLoom::EN` / `JA` 与 11 字段 `AnkiLoom_Basic`）

### 环境变量与 `.env` 优先级
- **模板插值（`${VAR}` / `${VAR:-default}`）**：同时读取当前工作目录与配置文件同级目录 `.env`，真实系统环境变量（`os.environ`）优先，不污染全局进程环境。
- **容器级直接覆盖键**：仅读取真实 `os.environ`（如 Docker `environment`），优先级为 **`os.environ > config.local.yaml > 内置默认`**：
  - `ANKILOOM_HOST` → `runtime.host`
  - `ANKILOOM_PORT` → `runtime.port`
  - `ANKILOOM_DELIVERY_MODE` → `anki.delivery_mode`（在网页设置抽屉标注来源为 `.env / 环境变量锁定`）
  - `ANKILOOM_ANKI_CONNECT_URL` → `anki.connect_url`
  - `ANKILOOM_API_TOKEN` → `auth.api_token`

### 网页抽屉、YAML 规范与热重载机制
- **YAML 1.2 同源读写与统一双引号**：后端读取与写入均使用 `ruamel.yaml`（YAML 1.2），CLI 与网页抽屉自动写入的字符串值统一使用英文双引号 `"..."`（与 `config.template.yaml` 一致），彻底避免 `"off"` / `"yes"` / `"no"` 或版本号被误解析为布尔值/浮点数而与 Schema 校验冲突。手写配置时也建议所有字符串值统一加双引号。
- **Tab 1（快捷配置与自检）**：经 `ruamel.yaml` round-trip 保注释原地合并，支持一键连通性自检、按模块独立拖拽优先级与切换调度模式、切换 LLM/TTS 与去重策略。`anki.delivery_mode` 在抽屉中为**只读状态卡**（避免与环境变量冲突），`llm.providers.*.api_key` 与 `auth.api_token` 绝不回写或泄露明文。
- **Tab 2（高级 YAML）**：编辑原始 YAML，保存前执行语法（`E-CFG-YAML`）与 Pydantic Schema 强校验（`E-CFG-SCHEMA`，含正则预编译），原子落盘并立即热重载。
- **精准缓存失效**：单本词典的缓存键包含 `parser_version` 与解析配置指纹哈希，修改单本词典配置时仅失效该词典缓存，绝不清空 `dict_cache.db` 或磁盘 `anki_schema` 缓存；前端自动触发 `?reaggregate=true` 刷新候选池并保护已手改的选区。

---

## 2. `storage` — 本地存储路径

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `default_intake_path` | `string \| null` | `null` | 可选默认进料 `.xlsx`/`.csv` 路径 |
| `intake_sheet_name` | `string \| null` | `null` | 读取 `.xlsx` 时的指定工作表名；`null` 取首个工作表 |
| `dict_dir` | `string \| null` | `null` | 由 `ankiloom setup` 自动记录的本地词典根目录 |
| `snapshot_export_dir` | `string` | `"./data/snapshots"` | 导出 Anki 只读 `.xlsx` 快照的默认目录 |
| `apkg_export_dir` | `string` | `"./data/exports"` | `.apkg` 导出历史包留存目录（支持随时重新下载） |
| `anki_schema_cache_dir` | `string` | `"./data/anki_schema"` | Anki 实时拉取模板的自动缓存目录与 `anki-schema` 默认输出目录 |
| `sqlite_state_db` | `string` | `"./data/workbench.db"` | 工作台队列与本地同步历史 SQLite（强制 `WAL` + `busy_timeout=5000`） |
| `sqlite_dict_cache_db` | `string` | `"./data/dict_cache.db"` | 单词典结构化解析缓存库 |
| `tts_cache_dir` | `string` | `"./data/tts_cache"` | TTS 合成音频与 `ffmpeg` 转码 MP3 缓存目录 |
| `local_media_dir` | `string` | `"./data/media"` | `local://` 虚拟 URI 引用的本地静态音频目录 |

---

## 3. `runtime` — 运行时与预取并发

| 参数 | 类型 | 默认值 | 范围 / 说明 |
| :--- | :--- | :--- | :--- |
| `default_lang` | `string` | `"en"` | 进料未指定语种时的默认语种代码 |
| `prefetch_window` | `int` | `3` | `0..20`。审当前词时后台预热后续 `N` 个词 |
| `background_concurrency` | `int` | `2` | `1..16`。P2 后台预热最大 `asyncio` 并发数 |
| `host` | `string` | `"127.0.0.1"` | 监听地址（需局域网手机访问可设为 `"0.0.0.0"`） |
| `port` | `int` | `8766` | FastAPI 单进程端口 |

---

## 4. `auth` — 可选单用户安全门禁

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `api_token` | `string` | `""` | 留空关闭门禁（适合本机或 Tailscale/局域网）；公网 HTTPS 部署建议通过 `${ANKILOOM_API_TOKEN:-}` 注入强口令 |
| `cookie_max_age_days` | `int` | `30` | `1..365`。浏览器解锁后的 `HttpOnly` 会话 Cookie 有效期（天） |

---

## 5. `llm` — 模型提供商与任务路由

统一采用 **OpenAI 兼容协议**（`/chat/completions`），内置思考模型标签（`<think>`/`<thinking>`/`<reasoning>`/`<thought>`）与围栏清洗。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `default_provider` | `string` | `"local_ollama"` | `task_routing` 未命中时的回退 Provider |
| `providers.<name>.base_url` | `string` | — | OpenAI 兼容基地址 |
| `providers.<name>.api_key` | `string` | `""` | 密钥，推荐 `"${ENV_LLM_API_KEY}"` |
| `providers.<name>.model` | `string` | — | 模型名 |
| `providers.<name>.timeout_sec` | `float` | `30.0` | 单次请求超时（秒）；慢速或思考模型建议 `120`–`180` |
| `providers.<name>.max_retries` | `int` | `2` | JSON 校验失败或网络抖动最大重试次数 |
| `providers.<name>.supports_json_schema` | `bool` | `true` | 是否启用 `response_format` JSON 模式 |
| `providers.<name>.warmup_on_startup` | `bool` | `false` | 启动时异步预热模型权重 |
| `providers.<name>.extra_body` | `dict` | `{}` | 透传给推理接口的附加参数（如 Ollama `keep_alive: "20m"`） |
| `task_routing.l3_mdx_extraction` | `string` | `"local_ollama"` | `L3_LLM` 词典提取模型 |
| `task_routing.example_generation` | `string` | `"local_ollama"` | 审卡 `G` 键 AI 造句模型 |

---

## 6. `tts` — 语音合成兜底

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `enabled` | `bool` | `true` | 是否启用 TTS 合成与缺失音频降级兜底 |
| `default_engine` | `string` | `"edge_tts"` | 默认引擎 |
| `voices` | `dict[lang, voice]` | `en: en-GB-SoniaNeural`<br>`ja: ja-JP-NanamiNeural` | 按语种配置的默认音色（可用 `uv run edge-tts --list-voices` 查询） |
| `auto_generate_on_select` | `bool` | `true` | 选中无原声例句时自动合成 TTS |

---

## 7. `dictionaries` — 分语种多源词典引擎

按语种代码分组（`dictionaries.<lang>`），支持 `en`、`ja`、`de`、`fr` 等任意语种。

### 语种组参数（`dictionaries.<lang>`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `example_sort_mode` | `"by_priority" \| "interleave"` | `"by_priority"` | 多词典例句排序：按优先级分块 或 轮询混排 |
| `sources` | `list[DictionarySource]` | `[]` | 词典列表（组内 `id` 不可重复） |
| `field_priority` | `{ipa, word_audio, definition, examples}` | 各空列表 | 四个模块各自独立的词典优先级列表 |

### 单本词典参数（`dictionaries.<lang>.sources[]`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `string` | **必填** | 词典短 ID（建议纯小写 ASCII/数字/下划线） |
| `label` | `string` | 同 `id` | 网页端来源徽标显示名 |
| `enabled` | `bool` | `true` | 全局开关 |
| `tier` | `"L1_JSON" \| "L2_CSS" \| "L3_LLM"` | **必填** | 解析层级（`L1_JSON` 需符合 [标准 JSONL 契约](JSONL_SCHEMA.md)） |
| `trigger_mode` | `"always" \| "fallback" \| "on_demand"` | `"always"` | 默认调度模式（各模块未单独配置时继承此值） |
| `module_modes` | `dict[ipa\|word_audio\|definition\|examples, always\|fallback\|on_demand\|off]` | `{}` | 按模块独立覆盖调度模式（如某词典只开 `ipa`/`word_audio` 为 `always`，关闭 `definition`/`examples`） |
| `fallback_when` | `list[string]` | `[]` | 仅 `fallback` 生效：`ipa_empty`、`word_audio_empty`、`definition_empty`、`examples_empty` |
| `raw_sqlite_path` | `string` | **必填** | Raw Layer SQLite 路径 |
| `parser_version` | `string` | `"1.0.0"` | 解析版本号（修改选择器或变换原语会自动派生新指纹，一般无需手改） |
| `selectors` | `dict[string, string]` | `{}` | `L2_CSS` 选择器映射，详见 [词典适配指南](dictionary-adaptation.md) |
| `field_transforms` | `dict[string, FieldTransform]` | `{}` | 声明式原语：`multi_match`、`join_with`、`inherit_previous`、`exclude_selectors`、`regex_rules` |
| `regex_preserve_audio` | `string` | `sound://[^"'\s]+` | `L3_LLM` 音频白名单正则 |
| `assets_dir` | `string \| null` | `null` | 原词典逃生舱配套 `.css` / `.js` / 图片目录 |
| `css_files` / `js_files` | `list[string]` | `[]` | 留空自动加载 `assets_dir` 下全部对应文件 |

---

## 8. `anki` — 智能输出通道与模板映射

### 全局参数（`anki`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `delivery_mode` | `"hybrid" \| "ankiconnect" \| "apkg"` | **`"hybrid"`** | 智能输出模式（见下表）。在网页抽屉中为只读展示，须修改此字段或环境变量 `ANKILOOM_DELIVERY_MODE` |
| `apkg_history_limit` | `int` | `20` | `1..200`。服务端保留最近 N 次 `.apkg` 导出批次 |
| `connect_url` | `string` | `"http://127.0.0.1:8765"` | AnkiConnect HTTP RPC 地址 |
| `api_version` | `int` | `6` | AnkiConnect 协议版本 |
| `timeout_sec` | `float` | `3.0` | 单次 RPC 超时（秒） |
| `reloom_flag` | `int` | `2` | 返工旗标色号（`1`–`7`，`2` 为橙旗） |
| `auto_provision` | `bool` | `true` | 缺失默认牌组/模板时幂等创建；**对接自定义已有模板时建议设为 `false`** |

#### `delivery_mode` 智能通道行为矩阵

| `delivery_mode` | Anki 在线状态 | 生效通道（主按钮） | 进料去重 | Re-loom / 快照 | 导出 `.apkg` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`hybrid`（默认）** | 在线 | `ankiconnect`（直推） | 实时 SSOT | 可用 | 可用（更多菜单次要入口） |
| **`hybrid`（默认）** | 离线 | `apkg`（自动降级） | 自动本地历史去重（免 503，摘要提示） | 隐藏 / 503 提示已切 APKG | 主按钮直接导出 |
| **`ankiconnect`** | 在线 / 离线 | `ankiconnect`（直推） | 实时 SSOT（离线 503 须手动确认降级） | 可用 | 禁用 |
| **`apkg`** | 不探测（零 RPC） | `apkg`（打包） | 本地历史去重（免 503） | 禁用（`400`） | 主按钮直接导出 |

> `hybrid` 模式下前端每 30 秒（页面可见时）及切回窗口时自动探测一次，服务端带 10 秒 TTL 缓存。

### 分语种映射参数（`anki.mappings.<lang>`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `deck` | `string` | `AnkiLoom::<LANG>` | 目标牌组名（支持 `::` 层级） |
| `note_type` | `string` | `"AnkiLoom_Basic"` | 笔记类型名，严格区分大小写 |
| `dedup_field` | `string` | `"Word"` | 首字段 / 默认去重字段 |
| `headword_field` | `string \| null` | `null` | 首字段为 UID（如 `{{ proposal.proposal_id }}`）时显式指定词头字段；缺省自动从 `fields` 反推 |
| `dedup_mode` | `"strict" \| "warn" \| "off"` | `"strict"` | 进料去重：`strict` 严格拦截、`warn` 允许一词多卡并提示已有张数、`off` 关闭去重 |
| `allow_duplicate` | `bool \| null` | `null` | 显式控制 `addNote` 的 `allowDuplicate`（缺省 `strict=false`，`warn/off=true`） |
| `tags` | `list[string]` | `["ankiloom", "lang::<lang>"]` | 建卡标签（建议保留 `lang::<lang>` 供 Re-loom 识别语种） |
| `fields` | `dict[AnkiField, Jinja2]` | 11 字段默认映射 | 声明式字段映射；未列出的自定义模板字段建卡留空、返工绝不触碰 |
| `reloom_updatable_fields` | `list[string]` | 7 个核心装配字段 | **防覆盖铁律白名单**（默认严格排除 `Notes`/`Extra`/`ID`） |
| `editable_extra_fields` | `list[{key, label, multiline, placeholder, anki_field}]` | `[]` | 可选：在中栏提供默认折叠的自维护字段编辑区（禁止使用保留键 `reloom_original`） |
| `schema_file` | `string \| null` | `null` | 可选：由 `uv run ankiloom anki-schema` 固化的真实模板 JSON，确保云端 `.apkg` 导出零克隆 |
| `preview` | `object \| null` | `null` | 可选：仅覆盖预览卡面（`card_name`、`front`/`back`/`css` 或 `*_file`），绝不与真实 `model_id` 混用导出 |

> 接入已有自定义模板详见 **[自定义 Anki 模板接入指南](anki-template-guide.md)**。
