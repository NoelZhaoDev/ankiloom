# AnkiLoom 仓库开发与协作规范（AGENTS.md）

本文件对所有在本仓库工作的编码 Agent 长期生效。动手修改代码前，必须严格遵守以下红线。

## 1. 架构硬红线（不可违背）

* **唯一真理源（SSOT）**：Anki 是卡片数据的唯一真理源。**严禁**编写任何回写用户 Excel 文件的代码，**严禁**引入 OneDrive 文件锁检测或双向 Diff 同步逻辑。
* **极简界面约束**：前端必须为单一视图（无路由、无列表页、无统计页、无独立配置路由页，配置功能严格限定在右侧滑出抽屉内），构建为纯静态文件由 FastAPI 托管。
* **轻量运行时**：并发与后台预热仅允许使用 Python 原生 `asyncio`，**严禁**引入 Redis、Celery、PostgreSQL 等外部重型服务。
* **核心与私有解耦**：所有词典路径、Anki 模板映射与字段名必须通过 YAML 配置驱动，严禁在核心业务逻辑中硬编码具体词典名或单一语种字段。
* **防覆盖铁律**：Re-loom（旧卡返工）模式推送 `updateNoteFields` 时，必须严格按 `reloom_updatable_fields` 白名单过滤字段，绝对禁止覆盖未授权字段（如用户的 `Notes`）。

## 2. 开发工作流与测试纪律

* **先计划后编码**：每个阶段动工前，先列出本阶段改动文件清单与验收命令，等待人类确认后再写代码。
* **里程碑闭环**：每完成一个里程碑，必须运行 `pytest` 及前端构建校验，确保全部通过后方可向人类汇报并进入下一阶段。
* **词典测试夹具纪律**：
  * 自动化测试严禁依赖任何外部版权 `.mdx`/`.mdd` 文件。
  * 必须通过脚本在 `tests/` 中动态合成微型 `.mdx`/`.mdd` 测试夹具，确保仓库 100% 开源合规且 CI 可独立复现。
  * 编写特定词典的 `L2_CSS` 配置时，只采信从本工具 SQLite 索引导出的纯净原始 HTML，绝不采信第三方词典 GUI 软件渲染污染后的 HTML。
* **SQLite 并发纪律**：所有数据库连接初始化必须启用 `WAL` 模式与 `busy_timeout = 5000`。

## 3. Python 环境隔离铁律（严禁违反）
- **严禁污染全局环境**：禁止在任何情况下执行裸 `pip install`、`python`、`pytest`，严禁读写系统 Python 或 conda `base` 环境。
- **强制使用 `uv` 管理项目沙箱**：
  - 锁定项目 Python 版本（3.12+），所有依赖必须通过 `uv add` / `uv add --dev` 写入 `pyproject.toml` 与 `uv.lock`。
  - 所有命令、脚本、本地服务与测试必须统一通过 `uv run <command>` 执行（例如 `uv run pytest`、`uv run uvicorn ...`），确保在无状态子 Shell 中始终隔离于项目本地 `.venv/`。
- **启动前预检**：执行任何 Python 相关操作前，先运行 `uv --version` 检查可用性；若未安装，立即中止并提示用户安装，禁止擅自降级使用全局 `pip`。

## 4. 零配置约定与自动化测试纪律
- **默认契约优先**：
  - 输入端默认约定 3 列结构（`headword`、`lang`、`context_hint`）及纯文本行粘贴，不强制要求用户提供外部模板映射或样本文件。
  - 输出端必须内置 AnkiConnect 自动初始化逻辑（`createDeck` / `createModel`），检测到缺失时自动创建默认牌组与 `AnkiLoom_Basic` 笔记类型；若已存在则幂等跳过，绝不覆盖用户手动微调过的模板样式。
- **无版权测试夹具规范**：
  - 严禁向仓库提交任何真实商业 `.mdx`/`.mdd` 文件、个人词表或音频资产。
  - 里程碑 1 的自动化测试必须在 `pytest` fixture 中通过代码动态合成微型 `.mdx`/`.mdd`（至少覆盖普通词条、`@@@LINK=` 循环/多跳测试、二进制音频流读取）及测试 `.xlsx`，保证脱离外部文件即可在任意机器一键跑通全部测试。
- **真实词典适配纪律**：编写真实词典的 `L2_CSS` 选择器时，必须从本地已建好的 SQLite Raw 表导出纯净原始 HTML 样本，禁止基于第三方词典软件渲染后的 HTML 编写解析规则。

## 5. Git 版本控制与安全边界
- 每次提交前必须执行 `git status` 检查，严禁盲目使用 `git add .` 导致 `config.local.yaml`、`.env`、`*.mdx`、`*.mdd`、`*.db`、`*.sqlite` 或 `data/` 误入版本库。
- 按里程碑粒度执行符合 Conventional Commits 规范的本地提交，前提是当前里程碑对应 `uv run pytest` 全量通过。
- 仅允许本地分支操作与本地提交，**禁止自动执行 `git push` 或任何破坏性历史重写命令**。

## 6. V1 / V1.1 / V1.2 实战避坑与实现细节守则
- **MDict 纯 Python 流式读取铁律**：Python 3.13 下传统 `readmdict` / `mdict-utils` 存在 `python-lzo` 编译与 `distutils` 移除风险，必须继续维护内置纯 Python 流式解析器（`mdict_reader.py`）；严禁将 `.mdx`/`.mdd` 整文件 `read_bytes()` 载入内存，必须保持文件句柄分块读取以应对 GB 级真实 `.mdd`。
- **AnkiConnect 摘旗字段名与测试隔离**：调用 `setSpecificValueOfCard` 清除旗标时，`keys` 必须为复数 `["flags"]`（非 `"flag"`）、须带 `warning_check=True`，并按 `current_flags & ~0x7` 仅清除低 3 位；涉及 FastAPI / 进料去重的自动化测试必须显式注入 Mock/Offline `AnkiConnectClient`，避免命中本机已开启的真实桌面 Anki（`:8765`）。
- **L2_CSS 文本提取与同形词头配对**：解析词典 HTML 文本必须使用 `get_text("", strip=False)` 再替换 `\xa0` 并折叠空白，禁止使用 `get_text(" ")` 以免把行内音标标签（如 `ˈæp<i>ə</i>l`）拆碎；多同形词头词典应使用可选 `entry_head` 选择器分块配对音标与英/美音频，Raw SQLite 查词需保持 `ORDER BY (key = ?) DESC, id ASC` 使大小写精确匹配优先。
- **`ffmpeg` 运行时动态检测与降级**：严禁假设宿主机已安装 `ffmpeg`；处理 `.mdd` 魔数识别出的 `.spx`（Ogg/Speex）音频时必须通过 `shutil.which("ffmpeg")` 运行时检测，缺失或转码失败统一走 `E-MDD-MISS` 降级 TTS，且单元测试须同时覆盖有/无 `ffmpeg` 双路径。
- **前端单屏静态构建与只读进料**：读取 `.xlsx` 必须先读入内存 `BytesIO` 再只读打开（保障源文件 `mtime` 与字节零变更）；每次修改 `frontend/src/` 后必须运行 `cd frontend && npm run build` 刷新 `frontend/dist/` 才能在 FastAPI 单端口服务生效，且严禁在前端引入任何路由库。
- **`.env` 自动加载与思考模型 JSON 清洗**：`config.py` 必须加载配置文件同级及工作目录 `.env`（且真实 `os.environ` 优先级更高、不污染全局环境变量），避免 `${ENV_VAR}` 静默解析为空导致云端 API 无鉴权请求；LLM 客户端输出清洗（`_strip_json_fences`）必须剥离 `<think>`/`<thinking>`/`<reasoning>`/`<thought>`/`<analysis>` 标签（含孤立闭合标签）、BOM/零宽字符、Markdown 围栏与外层尾随逗号，且提取 JSON 时须优先外层对象起点（防止跳过含尾随逗号的外层对象而误提取内层子对象）；后端 LLM 路由须捕获 `LLMRequestError`/`LLMFormatError` 返回结构化 JSON，前端 `requestJson` 须对非 JSON 错误体做安全兜底，杜绝裸 500 文本引发 `Unexpected token 'I'`。
- **纯文本进料 Tab 键拦截与软空格容错**：HTML `<textarea>` 默认按 `Tab` 会转移焦点，前端进料框必须显式拦截 `Tab` 键在光标处插入 `\t` 并支持从 HTML 表格粘贴还原 `\t`；后端 `parse_quick_paste` 须兼容 `\t` 与 2 个及以上连续空格/NBSP/全角空格分隔，但严禁按单空格切分以免拆坏英文多词短语（如 `break down`）。
- **默认 3 列 `context_hint` 到 `Notes` 的模板映射**：`importer.py` 将 `context_hint` 作为核心列存入 `CardProposal.context_hint` 而非 `raw_row`，因此默认 Anki 映射模板必须使用 `{{ raw_row.notes or proposal.context_hint or '' }}`（仅写 `raw_row.notes` 会导致默认 3 列 Excel 推送时 `Notes` 恒为空），且 `Notes` 仍须严格排除在 `reloom_updatable_fields` 之外。
- **SSOT 进料去重与离线历史缓存边界**：`AnkiSyncService.find_existing_headwords` 禁止静默吞掉 `AnkiOfflineError` 返回空集（否则上层无法区分“在线未命中”与“Anki 离线”）；Anki 在线时去重必须严格以「本地活跃队列（`PENDING`/`ENRICHED`/`APPROVED`）∪ Anki 实时 `findNotes`」为准，确保在 Anki 删除卡片后可立即重导，同时**不得清空**本地 `synced_headwords` 历史表；Anki 离线时默认返回 `503 E-ANKI-OFF` 提醒用户开启 Anki，仅在用户明知风险显式确认（`allow_offline_fallback=true`）后，才启用完整本地历史（含 `synced_headwords` 与 `SYNCED`）强行拦重。
- **Raw ADTS `.aac` 魔数区分与跨端音频兼容**：`media/resolver.py` 的 `detect_audio_format` 严禁仅凭 `data[0] == 0xFF and (data[1] & 0xE0) == 0xE0` 判定 MP3，否则会把原始 ADTS AAC 帧头（`0xFFF0`/`0xFFF1`/`0xFFF8`/`0xFFF9`，MPEG layer 位为 `00`）误判为 `("mp3", "audio/mpeg")` 引发浏览器与 AnkiMobile 播放异常；必须优先用 `(data[1] & 0xF6) == 0xF0` 识别为 `("aac", "audio/aac")`，MP3 帧同步须额外校验 `(data[1] & 0x06) != 0x00`；处理 `.aac` 时有 `ffmpeg` 走缓存转码 `.mp3`，无 `ffmpeg` 或转码失败则按原生 `audio/aac` 安全透传（不丢失原生词典音频，区别于 `.spx` 强制 `E-MDD-MISS` 降级 TTS）。
- **一对多 `@@@LINK=`、直接词条重叠与多卷 `.mdd` 建库**：日语等词典存在大量同音/同形词一对多 `@@@LINK=` 以及同一词头同时命中 `entries` 与 `links` 的情况；`RawDictStore` 严禁对初始 `links` 查询使用 `LIMIT 1`，必须按 `ORDER BY (source_key = ?) DESC, rowid ASC` 展开全部跳转目标并与直接词条按 `entries.id` 去重合并（直接词条置前），同时用 `max_link_targets`（默认 20）限制单假名等超宽扇出；多目标合并时 `resolved_key` 应保留原查询词头以保证原文抽屉可取回完整同音词条。另，多卷 `.mdd` 常将插图与音频分卷存放，建库前应先检视各卷内容，必要时用 `ankiloom index --mdd` 仅挂载音频卷避免无用图片撑大 SQLite。
- **Pydantic v2 `RootModel` 默认构造的 `PydanticUndefined` 陷阱与 V1 扁平格式拦截**：V1.1 废弃旧版扁平 `dictionaries.sources` / `priority_by_lang` 后，`DictionariesConfig` 使用 `RootModel[dict[str, LanguageDictionariesConfig]]`；当其通过 `Field(default_factory=DictionariesConfig)` 无参构造时，Pydantic v2 会向 `@model_validator(mode="before")` 传入 `pydantic_core.PydanticUndefined`，校验器必须显式判断 `data is None or data is PydanticUndefined` 返回 `{}`，否则所有默认 `AppConfig()` 初始化均会抛出校验异常；同时须在校验器中显式拒绝 `sources` / `priority_by_lang` 键，防止旧格式静默混入。
- **配置保注释原子写盘、写目标隔离与热重载不杀缓存**：`resolve_config_paths` 在缺省回退读取 `config.template.yaml` 时，写目标必须锁定为 `config.local.yaml`，**严禁**覆盖受 Git 追踪的模板文件；Tab 1 结构化更新（`PUT /api/config`）必须经 `ruamel.yaml` round-trip 模式原地合并节点保留注释，且绝不覆写 `llm.providers.*.api_key`（防止前端脱敏掩码回写破坏真实密钥或 `${ENV_VAR}` 占位符）；所有配置写盘必须在语法解析与 Pydantic 校验全通过后，采用同目录临时文件 `fsync` + `os.replace` 原子替换；内存热重载（`AppContainer.reload_config`）须同步刷新全部持有 `config` 引用的子服务，并**严禁清空 `dict_cache.db`** 单词典缓存。
- **多源慢路径 L3 精确投递、`on_demand` 防覆盖与 `field_priority` 保护**：多源调度严禁以 `tier_used != "L3_LLM"` 粗粒度触发后台慢路径（否则未满足 `fallback_when` 的 L3 词典会被调度器误跑）；必须由聚合器在 `parser_trace.pending_l3_dicts` 精确记录命中词条且未缓存的待跑 L3 ID 供 `PrefetchScheduler` 消费。`POST /api/proposals/{id}/enrich/{dict_id}` 增量合并严禁触碰 `proposal.selected_fields`，前端合并回调亦不得覆盖编辑中的 `definitionDraft`；抽屉 Tab 1 仅在用户主动拖拽或点击上下箭重排某语种词典时才同步更新该语种 `field_priority`，避免无关修改冲掉 YAML 中定制的字段级精细排序。
- **侧滑配置抽屉热键挂起与 `Esc` 优先响应**：配置抽屉打开期间必须将 `disabled: intakeOpen || settingsDrawerOpen` 传入 `useHotkeys` 彻底挂起所有审核区快捷键（含全局 `Cmd/Ctrl+Enter`），而 `useHotkeys` 须在检查 `disabled` 之前处理 `Escape` 以保证随时按 `Esc` 收起抽屉；Tab 2 原始 YAML 编辑框须拦截 `Tab` 键插入 2 空格，避免焦外跳走。
- **声明式 `field_transforms` 封板与禁止词典特判（V1.2）**：严禁在 `tier_l2.py` 中为特定商业词典（如 CEPD18 伪元素 `/`、日语 DJS 多选择器、英语多词性子块丢音标）编写 `if dict_id == ...` 硬编码补丁；此类词典 DOM 差异一律通过 YAML 配置驱动的通用原语 `field_transforms`（`multi_match: split|join`、`join_with`、`inherit_previous`、`regex_rules`）由用户自助适配，且正则须在 Pydantic 校验期预编译，非法正则直接返回 `422 E-CFG-SCHEMA`。
- **配置指纹派生缓存键与热重载轻量重聚合（V1.2）**：`dict_cache.db` 严禁在热重载时整库清空；`DictionarySourceConfig.effective_cache_version()` 将 `parser_version`、`tier`、`selectors`、`field_transforms`、`regex_preserve_audio` 的短哈希并入缓存键，使修改单本词典配置时自动失效该词典旧缓存且未改词典保持 100% 命中；配置保存热重载后，前端须通过 `GET /api/proposals/{id}?reaggregate=true`（或 `POST /reaggregate`）刷新候选池并严格保留非空人工编辑过的 `selected_fields`。
- **按需补充模块持久化与契约向后兼容（V1.2）**：`OnDemandDictInfo` 须保持 `{id, label, tier, triggered}` 精简字段，按词典记录的已激活模块集合持久化在 `parser_trace.on_demand_fields`；`POST/DELETE /api/proposals/{id}/enrich/{dict_id}` 支持按 `pronunciations`/`definitions`/`examples` 独立注入与持久化撤回（全部模块撤回时清理 `sources_used` 与 `raw_html_refs` 并重置 `triggered = false`）；释义来源元数据通过增量字段 `candidates.definition_items` 承载，保持 `candidates.definitions` 向后兼容。
- **队列清理安全边界与无音频 IPA 点选高亮（V1.2）**：`DELETE /api/proposals/{id}` 与 `DELETE /api/proposals?status=SKIPPED` 仅删除 `proposals` 队列记录，**严禁**触碰 `synced_headwords` 历史表或批量删除 `SYNCED` 记录；点选 `audio_uri === null` 的纯文本音标候选时，前端应仅发送 `{ ipa }` 保留已有 `word_audio_uri`，且选中态判定在无精确 `(ipa, audio_uri)` 命中时回退按 `ipa` 匹配（避免后端 `if body.word_audio_uri is not None` 忽略 `null` 导致选中态丢失）。
- **逃生舱配套资源安全隔离与自定义 Anki 预览沙箱（V1.2）**：`GET /api/dicts/{dict_id}/assets/{path}` 必须通过 `Path.resolve().is_relative_to(base_dir)` 严防路径穿越并支持回退查询 SQLite `media` 表；原词典逃生舱与自定义 Anki 模板预览均使用 `sandbox="allow-scripts"`（禁止 `allow-same-origin`）隔离第三方 CSS/JS，仅经 `postMessage` 桥接 `sound://` 与 `[sound:...]` 音频试听；自定义模板解析按「YAML `anki.mappings.<lang>.preview` → AnkiConnect `modelTemplates`/`modelStyling`（2s 超时）→ 内置 `AnkiLoom_Basic`」三级降级。
- **Tailwind v4 暗色模式反转对比度、精确断点与窄屏 `Esc` 优先序（V1.2）**：Tailwind CSS v4 类切换暗色必须在 `index.css` 声明 `@custom-variant dark (&:where(.dark, .dark *))`；暗色选中态胶囊若使用浅底（`dark:bg-stone-100`），其内部来源徽标（`sourceColors.ts` `selectedBadge`）必须显式切换为深色高对比文字（`dark:text-*-800/900`）杜绝白底白字；1440px 三栏右宽须使用 `min-[1440px]:w-[32%]`（而非 Tailwind 默认 1536px 的 `2xl:`）；`useHotkeys` 的 `Esc` 处理链必须在 `activeElement.blur()` 之前关闭 `settingsDrawerOpen`、`intakeOpen`、`snapshotModalOpen` 及中/窄屏侧滑抽屉，避免焦点留在触发按钮上导致首次按 `Esc` 仅失焦不关抽屉。
- **自定义 Anki 模板 Re-loom 字段反填与 `inspect-anki` 测试隔离（V1.2+）**：`AnkiSyncService.pull_flagged_for_reloom` 严禁硬编码读取 `"IPA"`/`"Meaning"`/`"Sentence"`/`"SentenceTrans"`，必须通过 `_infer_anki_field_for_selected` 从 `mapping.fields` 反推引用 `selected_fields.*` 的目标字段名（找不到时再回退内置字段名），确保自定义多字段模板返工时完整预填原卡内容且不破坏 `reloom_updatable_fields` 防覆盖白名单；CLI 中访问 AnkiConnect 的子命令须经模块级工厂函数（如 `_create_anki_client`）创建客户端以便单测注入 Mock，严禁命中真实 `:8765`。
- **词典样本全库跨步抽样与保结构 DOM 瘦身（V1.2+）**：真实商业词典的大词（如 `record`、`apple`）原始 HTML 动辄 70KB+，严禁直接要求非 Agent 网页对话用户粘贴全量 HTML 或将样本落盘至仓库根目录；`pick_representative_headwords` 严禁仅用 `ORDER BY id ASC LIMIT N`（否则日语词典开头 A-Z 区会全抽到英文缩写），必须按 `id % stride = 0` 全库均匀跨步抽样、过滤全大写/数字缩写，并在 `ja`/`zh`/`ko` 语种下优先匹配 CJK/假名词头；`compact_raw_html` 须按 `(tag, classes)` 折叠重复兄弟节点并保留首个含 `sound://` 子块，确保 100% 保留标签/类名/`sound://` 供选择器编写；导出提示词包与临时样本默认落至 `.gitignore` 拦截的 `./data/`。
- **MDict 低开销只读探测与 `test-parse` 分层作用域诊断（V1.2+）**：`MDictReader.probe()` 仅读取头信息、键索引与首个记录块 4 字节压缩标志（严禁全量解压记录块），以低内存毫秒级预检 LZO/DRM 兼容性与多卷 `.mdd` 扩展名分布；`ankiloom test-parse` 统计 `selector_hits` 时必须严格复用 `L2CssParser` 的 `entry_head` → `sense_block` → `example_block` 层次作用域，严禁对整篇 `soup` 平铺调用 `soup.select()` 导致 `:scope >` 选择器误报 0 命中。
- **开源文档徽标兼容、双引号规范与无版权演示纪律（V1.2+）**：`README.md` 徽标统一采用 `img.shields.io/static/v1?label=...&message=...` 查询参数格式，避免路径段中的 `%2B` 在本地 IDE Markdown 预览器渲染失败；所有面向开源用户的文档与示例严禁出现私有本地路径、真实商业词典名或未加英文双引号的含中文/空格路径参数，所有界面演示截图必须基于纯代码合成的无版权词典夹具采集并及时清理临时演示目录。
- **结构化义项、嵌套剥离与默认折叠限量原则（V1.3）**：`DefinitionCandidate` 增量承载 `id`/`pos`/`original_text`/`translation`（保持 `definitions: list[str]` 与旧 `dict_cache.db` 软拆分 ` — ` 向后兼容）；`L2CssParser` 必须按 `<hr class="ankiloom-entry-sep"/>` 分块隔离跨同形词条的 POS/IPA 上下文，按直接父节点归组同块多词性标签，并在提取 `definition`/`example_text` 时按 Tag 实例 ID 无损剥离已命中的嵌套译文、内联词性、例句及 `field_transforms.<field>.exclude_selectors`（严禁词典特判）；前端 `DefinitionBuilder` 必须**默认折叠**并截断超量候选（上限 12 条，溢出引导至右侧原词典逃生舱），且按需补充「释」模块不得覆写编辑中的 `definitionDraft`。
- **模块级独立调度与同 IPA 聚合（V1.3）**：`DictionarySourceConfig` 支持可选 `module_modes` 对 `ipa`/`word_audio`/`definition`/`examples` 独立设置 `always|fallback|on_demand|off`（缺省继承 `trigger_mode`）；`OnDemandDictInfo` 须继续保持精简 4 字段，将每词典可用的按需模块集合写入 `parser_trace.on_demand_available_fields`，撤回混合模式词典的按需模块时严禁误删其 `always` 模块及 `raw_html_refs`；前端共用同一 IPA 的英/美发音须合并为单枚带口音按钮的胶囊并提供紧凑行内 IPA 编辑框，设置抽屉 Tab 1 按 4 个模块独立重排 `field_priority` 互不覆盖。
- **词头与 UID 首字段解耦及一词多卡边界（V1.3）**：`AnkiMappingConfig` 新增 `headword_field`、`dedup_mode: strict|warn|off`（默认 `strict`）与 `allow_duplicate`；Re-loom 拉取词头与 Anki 同词头统计必须通过 `resolved_headword_field()` / `resolved_dedup_query_field()` 解析，防止将 `ID: "{{ proposal.proposal_id }}"` 误作词头；`strict` 模式仍须保持离线 503 拦停与 `allowDuplicate=False`，`warn`/`off` 与 `POST /api/proposals/{id}/clone` 拆出的提案自动透传 `allowDuplicate=True`，且 Clone 仅插入队列紧随当前词后而不强制抢焦点。
- **Re-loom 合并例句拆分、`anki://` 原卡音频保留与防误覆盖（V1.3+）**：自定义模板将 `example_text` 与 `example_translation` 合并至同一字段（如 `{{ selected_fields.example_text }}{% if ... %}<br>{{ selected_fields.example_translation }}{% endif %}`）时，`pull_flagged_for_reloom` 严禁将整段原字段同时写入两个属性导致回写翻倍，必须通过 `_split_combined_example_field` 依据模板分隔符（兼容 `<br>`/`<br/>` 与包裹标签）拆分还原；拉取旧卡时必须同步读取原卡单词/例句 `[sound:...]` 转为 `anki://<filename>` 并记录 `selected_fields.extra.reloom_original` 快照（拆新卡 `clone` 时须剔除该快照），`MediaResolver` 经 AnkiConnect `retrieveMediaFile` 代理试听（缺失不降级 TTS），推送时 `anki://` 直接透传原文件名不重复 `storeMediaFile`；`PrefetchScheduler` 与 `approve_proposal` 严禁自动用 TTS 覆写未改动的 Re-loom 旧卡例句音频，前端须在发音与例句区提供「原卡 · 保持原样」与一键恢复入口。
- **V1.4 义项-例句联动、独立 `pos` 字段与声明式自维护字段防覆盖边界**：`L2CssParser` 仅在配置 `sense_block` 时为同块义项与例句分配 `sense_key`（无 `sense_block` 必须置 `None` 避免整词条误匹配），前端开启「仅看所选义项」遇零匹配时必须回退全量列表防空屏；`SelectedFields.pos` 对 `AnkiLoom_Basic` 保持零侵入，检测到模板映射 `selected_fields.pos` 时前端默认关闭释义词性前缀，勾选义项自动同步去重词性（`" / "` 拼接）且不得在手动输入时反向覆写；`anki.mappings.<lang>.editable_extra_fields` 禁止使用保留键 `reloom_original`（`PATCH` 与 `preview-fields` 亦须过滤该键），未配置时前端零渲染，Re-loom 模式下不在 `reloom_updatable_fields` 内的扩展字段须锁定只读，白名单扩展字段必须先从 Anki 反填旧卡原文并在 `_push_reloom_one` 执行「未初始化空值不覆盖非空 Anki 原字段」二次守卫。
- **V1.5 双输出模式、纯标准库 `.apkg`、可选门禁与后台预热 CAS 防覆盖**：内置 `AnkiLoom_Basic` 为 11 字段规范（含 `POS`/`Extra`/`ID`，固定 `ANKILOOM_BASIC_MODEL_ID` 杜绝 `.apkg` 导入克隆重复模板），`Notes`/`Extra`/`ID` 须严格排除在 `reloom_updatable_fields` 外；自定义 `note_type` 在 APKG 模式下通过 `schema_file`（由 `ankiloom inspect-anki --model ... --export-schema` 导出）保持与真实 Anki 一致的 `model_id`/完整字段/模板/CSS，缺省时须按映射字段动态生成回退模板（严禁套用 `{{Word}}`/`{{Meaning}}`）；`anki.delivery_mode == "apkg"` 下严禁发起 AnkiConnect 网络请求，进料查重走本地 `workbench.db` 历史免 503 拦停，且明确拒绝 Re-loom/Push/Snapshot（`400 E-MODE-UNSUPPORTED`），`hybrid` 模式导出 `.apkg` 须自动跳过 `reloom` 条目；`.apkg` 采用方案 A（导出即 `SYNCED` + `export_batches` 留存最近 N 批可重下防移动端下载中断）；可选门禁由 `ANKILOOM_API_TOKEN` 驱动（留空全放行，设值则拦截未认证 `/api/*` 且 `GET /api/config` 严禁泄露明文口令），`ANKILOOM_*` 直接环境变量覆盖仅读取真实 `os.environ`（防止工作区 `.env` 覆盖 YAML 编辑或污染单测），并必须为 `sandbox="allow-scripts"` 逃生舱配套资源签发路径票据（`/api/dicts/{id}/s/{ticket}/assets/...`）、为移动端 `<audio>`（支持 HTTP `Range` 206）与 `.apkg` 下载签发 `?mt=` 作用域票据解决 opaque origin 与 iOS AppleCoreMedia 丢 Cookie 引发的 401；`L2CssParser` 音标-音频配对须优先基于 DOM 包含/最近公共祖先关系并支持 `field_transforms.ipa.exclude_selectors`（严禁先去重 IPA 导致数量不等时将全部音频堆入首条音标），前端多音频音标胶囊内层须启用 `flex-wrap` + `max-w-full` 防窄屏撑爆；`PrefetchScheduler` 回写数据库必须经 `update_proposal_if_unmodified` 乐观 CAS 锁合并最新 `selected_fields` 与状态，杜绝后台预热覆盖并发 `PATCH`/`APPROVE` 修改。
