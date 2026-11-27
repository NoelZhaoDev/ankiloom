# 完整配置参数手册（`config.local.yaml`）

AnkiLoom 的全部核心能力（存储路径、多语种多词典调度、LLM/TTS 路由、Anki 模板映射）均由 YAML 配置驱动。本文档逐项说明所有配置参数、默认值、类型约束与运行期行为。

> **建议起点**：复制根目录的 [config.template.yaml](../config.template.yaml) 为 `config.local.yaml`（已被 `.gitignore` 严格忽略），并按需复制 [.env.example](../.env.example) 为 `.env` 存放云端 API Key。

---

## 1. 配置加载优先级、环境变量与热重载

### 加载优先级
启动 `uv run ankiloom serve` 或 CLI 工具时，按以下顺序定位配置文件：
1. 命令行显式传入 `--config / -c <path>`
2. 环境变量 `ANKILOOM_CONFIG` 指定的路径
3. 当前工作目录 `./config.local.yaml`
4. 当前工作目录 `./config.template.yaml`（**仅作只读回退**；在网页端保存配置时，写目标会自动锁定为 `./config.local.yaml`，绝不覆盖受 Git 追踪的模板文件）
5. 若以上均不存在，自动启用代码内置的零配置默认值

### `.env` 自动加载与 `${ENV_VAR}` 插值
- 配置加载时会自动读取**当前工作目录 `.env`** 以及**配置文件同级目录 `.env`**。
- 支持 `${VAR_NAME}` 与带默认值的 `${VAR_NAME:-fallback}` 语法（例如 `api_key: "${ENV_LLM_API_KEY}"`）。
- **真实系统环境变量（`os.environ`）优先级始终高于 `.env` 文件**，且读取 `.env` 不会污染全局进程环境变量。

### 网页端侧滑配置抽屉与热重载机制
点击工作台右上角齿轮图标可打开配置抽屉，包含两个视图：
- **Tab 1（快捷配置与自检）**：通过 `ruamel.yaml` 保注释原地合并，可一键自检所有连接、启停/重排词典、切换触发模式与 LLM/TTS 路由。**绝不覆写** `llm.providers.*.api_key`（前端仅展示脱敏掩码或 `${ENV_VAR}` 占位符）。
- **Tab 2（高级 YAML）**：直接编辑完整原始 YAML，保存前执行严格语法检查（`E-CFG-YAML`）与 Pydantic Schema 校验（`E-CFG-SCHEMA`，包含正则表达式预编译校验），校验通过后原子落盘并立即内存热重载。
- **单本词典精准缓存失效**：每次修改某本词典的 `tier`、`selectors`、`field_transforms`、`regex_preserve_audio` 或 `parser_version` 后，系统会自动将其短哈希拼入缓存键（`parser_version#<sha256前10位>`），**仅失效被修改词典的旧缓存**，其余词典缓存保持 100% 命中，且前端会自动重聚合当前词条并严格保留你已手改的释义/选区。

---

## 2. `storage` — 本地存储路径

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `default_intake_path` | `string \| null` | `null` | 可选默认进料 `.xlsx`/`.csv` 路径；网页端也支持直接上传文件或纯文本粘贴 |
| `intake_sheet_name` | `string \| null` | `null` | 读取 `.xlsx` 时的指定工作表名；为 `null` 时自动读取首个激活工作表 |
| `snapshot_export_dir` | `string` | `"./data/snapshots"` | 导出 Anki 只读 `.xlsx` 快照的默认目录（导出弹窗中也可临时指定其他目录） |
| `sqlite_state_db` | `string` | `"./data/workbench.db"` | 工作台队列状态与本地同步历史 SQLite 路径（自动启用 `WAL` 与 `busy_timeout=5000`） |
| `sqlite_dict_cache_db` | `string` | `"./data/dict_cache.db"` | 单词典结构化解析缓存库（按配置指纹自动版本隔离） |
| `tts_cache_dir` | `string` | `"./data/tts_cache"` | TTS 合成音频与 `ffmpeg` 转码 MP3 的本地缓存目录 |
| `local_media_dir` | `string` | `"./data/media"` | 供 `local://` 虚拟 URI 引用的本地静态音频目录 |

---

## 3. `runtime` — 运行时与预取并发

| 参数 | 类型 | 默认值 | 范围/说明 |
| :--- | :--- | :--- | :--- |
| `default_lang` | `string` | `"en"` | 进料未指定 `lang` 列或纯文本粘贴时的默认语种代码 |
| `prefetch_window` | `int` | `3` | `0..20`。审核当前词时，后台自动预热后续 `N` 个词的词典解析与首条 TTS |
| `background_concurrency` | `int` | `2` | `1..16`。P2 后台预热任务的最大 `asyncio` 并发数 |
| `host` | `string` | `"127.0.0.1"` | FastAPI 监听地址（默认仅监听本机回环地址保障安全） |
| `port` | `int` | `8766` | FastAPI 单进程端口（同时托管 `/api` 与静态前端界面） |

---

## 4. `llm` — 模型提供商与任务路由

统一走 **OpenAI 兼容协议**（`/chat/completions`），可无缝切换本地 Ollama、vLLM、LM Studio 或任意云端 API（OpenAI、Groq、DeepSeek、OpenRouter 等），内置思考模型标签清洗（自动剥离 `<think>`/`<thinking>`/`<reasoning>` 等标签与 Markdown 围栏）。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `default_provider` | `string` | `"local_ollama"` | 当 `task_routing` 未指定某任务时回退使用的 Provider 键名 |
| `providers.<name>.base_url` | `string` | — | OpenAI 兼容 API 基地址（如 `http://127.0.0.1:11434/v1`、`https://api.openai.com/v1`） |
| `providers.<name>.api_key` | `string` | `""` | 密钥，强烈建议使用 `"${ENV_LLM_API_KEY}"` 从 `.env` 注入；本地 Ollama 填 `"ollama"` 即可 |
| `providers.<name>.model` | `string` | — | 模型名称（如 `qwen2.5:7b`、`gpt-4o-mini`） |
| `providers.<name>.timeout_sec` | `float` | `30.0` | 单次请求超时（秒）；本地慢速或思考模型建议调高至 `120`–`180` |
| `providers.<name>.max_retries` | `int` | `2` | JSON 格式校验失败或网络抖动时的最大重试次数 |
| `providers.<name>.supports_json_schema` | `bool` | `true` | 是否支持 `response_format` JSON 模式；若某第三方中转不支持可设为 `false` |
| `providers.<name>.warmup_on_startup` | `bool` | `false` | 设为 `true` 时，在 `ankiloom serve` 启动阶段异步预加载本地模型权重 |
| `providers.<name>.extra_body` | `dict` | `{}` | 透传给推理接口的附加 JSON 参数（例如 Ollama 设置 `keep_alive: "20m"` 防止显存闲置卸载） |
| `task_routing.l3_mdx_extraction` | `string` | `"local_ollama"` | `L3_LLM` 词典解析使用的 Provider 键名 |
| `task_routing.example_generation` | `string` | `"local_ollama"` | 审卡界面按 `G` 键 AI 现编 3 条例句使用的 Provider 键名 |

---

## 5. `tts` — 语音合成兜底

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `enabled` | `bool` | `true` | 是否启用 TTS 合成与 `.mdd` 缺失/`.spx` 无 `ffmpeg` 时的音频降级兜底 |
| `default_engine` | `string` | `"edge_tts"` | 默认 TTS 引擎（内置基于微软 Edge 神经网络语音的 `edge_tts`） |
| `voices` | `dict[lang, voice]` | `en: en-GB-SoniaNeural`<br>`ja: ja-JP-NanamiNeural` | 按语种代码映射的默认音色名（可用 `uv run edge-tts --list-voices` 查看全部可用音色） |
| `auto_generate_on_select` | `bool` | `true` | 选中无原声例句时是否自动触发 TTS 合成以供试听与推送 |

---

## 6. `dictionaries` — 分语种多源词典引擎

V1.1+ 强制按**语种代码**分组（如 `en`、`ja`、`de`、`fr`），旧版 V1 的顶层扁平键 `dictionaries.sources` / `priority_by_lang` 会被校验器直接拒绝。

### 语种组参数（`dictionaries.<lang>`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `example_sort_mode` | `"by_priority" \| "interleave"` | `"by_priority"` | 多词典例句排序方式：`by_priority` 按词典优先级分块排列；`interleave` 多词典轮询混排 |
| `sources` | `list[DictionarySource]` | `[]` | 该语种挂载的词典清单（组内 `id` 不可重复） |
| `field_priority` | `object` | 各字段空列表 | 字段级精细优先级排序，支持 `ipa`、`word_audio`、`definition`、`examples` 四个列表（填词典 `id` 顺序；未列入的词典自动按 `sources` 声明顺序排在后面） |

### 单本词典参数（`dictionaries.<lang>.sources[]`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `string` | **必填** | 词典唯一短 ID（仅建议小写字母/数字/下划线，如 `en_learner`），用于缓存键、媒体 URI 与 `field_priority` |
| `label` | `string` | 同 `id` | 网页端来源徽标与按需补充按钮上显示的友好名称 |
| `enabled` | `bool` | `true` | 是否启用该词典（可在网页配置抽屉实时开关） |
| `tier` | `"L1_JSON" \| "L2_CSS" \| "L3_LLM"` | **必填** | 解析层级：原生 JSON / 确定性 CSS 选择器 / LLM 兜底提取 |
| `trigger_mode` | `"always" \| "fallback" \| "on_demand"` | `"always"` | 调度模式：`always` 必跑并行池、`fallback` 按空缺条件补漏、`on_demand` 仅在审卡页手动点选按模块补充 |
| `fallback_when` | `list[string]` | `[]` | 仅 `trigger_mode: "fallback"` 生效；可选值：`ipa_empty`、`word_audio_empty`、`definition_empty`、`examples_empty`（留空表示任一为空即触发） |
| `raw_sqlite_path` | `string` | **必填** | 由 `uv run ankiloom index` 生成的只读 Raw Layer SQLite 路径 |
| `parser_version` | `string` | `"1.0.0"` | 解析版本号（注：改动选择器或 `field_transforms` 时系统已自动计算指纹失效缓存，一般无需手动改此字段） |
| `selectors` | `dict[string, string]` | `{}` | `L2_CSS` 专用 CSS 选择器映射，详见 [词典适配指南](dictionary-adaptation.md) |
| `field_transforms` | `dict[string, FieldTransform]` | `{}` | 声明式字段合并与正则清洗原语（`multi_match`、`join_with`、`inherit_previous`、`regex_rules`），详见 [词典适配指南](dictionary-adaptation.md) |
| `regex_preserve_audio` | `string` | `sound://[^"'\s]+` | `L3_LLM` 专用音频白名单提取正则，防止模型幻觉篡改音频路径 |
| `assets_dir` | `string \| null` | `null` | 原词典逃生舱配套静态资源目录（放词典自带的 `.css` / `.js` / 图片，带路径穿越防护） |
| `css_files` | `list[string]` | `[]` | 显式指定加载的 CSS 文件名列表；留空时自动加载 `assets_dir` 下全部 `.css` |
| `js_files` | `list[string]` | `[]` | 显式指定加载的 JS 文件名列表；留空时自动加载 `assets_dir` 下全部 `.js` |

---

## 7. `anki` — 下游 AnkiConnect 与模板映射

### 全局参数（`anki`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `connect_url` | `string` | `"http://127.0.0.1:8765"` | AnkiConnect HTTP RPC 地址 |
| `api_version` | `int` | `6` | AnkiConnect 协议版本 |
| `timeout_sec` | `float` | `3.0` | AnkiConnect 单次请求超时（秒） |
| `reloom_flag` | `int` | `2` | 旧卡返工旗标色号（`1`=红、`2`=橙、`3`=绿、`4`=蓝、`5`=粉、`6`=青、`7`=紫） |
| `auto_provision` | `bool` | `true` | 推送前检测缺失牌组或笔记类型时自动创建（已存在则幂等跳过）；**接入自定义已有模板时建议改为 `false`** 防止拼错模板名误建新模板 |

### 分语种映射参数（`anki.mappings.<lang>`）

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `deck` | `string` | `AnkiLoom::<LANG>` | 目标 Anki 牌组名（支持 `::` 层级牌组） |
| `note_type` | `string` | `"AnkiLoom_Basic"` | 目标 Anki 笔记类型（Model）名称，严格区分大小写 |
| `dedup_field` | `string` | `"Word"` | 去重比对与 Re-loom 读词头所用的字段名（通常为该模板的第一个字段） |
| `tags` | `list[string]` | `["ankiloom", "lang::<lang>"]` | 新建卡片时自动附加的标签列表（`lang::<lang>` 也用于 Re-loom 语种识别） |
| `fields` | `dict[AnkiField, Jinja2Template]` | 见模板 | 声明式字段映射字典；**未写入此字典的 Anki 字段在建卡时将保持原样/留空** |
| `reloom_updatable_fields` | `list[string]` | 除 `Word`/`Notes` 外 6 字段 | **防覆盖铁律白名单**：Re-loom 返工推送 `updateNoteFields` 时，**仅允许修改此列表中的字段**，严禁将个人手写笔记字段加入其中 |
| `preview` | `object \| null` | `null` | 可选自定义实景预览配置（支持 `card_name`、内联 `front`/`back`/`css` 或外部文件路径 `front_file`/`back_file`/`css_file`）；留空且 `note_type` 非内置模板时，Anki 在线会自动从 AnkiConnect 拉取真实模板渲染 |

> 想让 AnkiLoom 接入你自己现有的复杂 Anki 模板，只接管核心几项字段？请继续阅读 **[自定义 Anki 模板局部接管指南](anki-template-guide.md)**。
