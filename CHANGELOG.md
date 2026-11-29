# Changelog

本文件记录 AnkiLoom 各主要版本的功能演进与架构里程碑。

## V1.6 — 智能 Hybrid 输出通道 + 统一 `ModelSchemaResolver` + 傻瓜化 CLI 与文档重构

- **智能输出通道（`DeliveryStateService`）**：
  - 默认 `anki.delivery_mode` 升级为 `hybrid`；`docker-compose.yml` 与 `.env.example` 不再强制注入默认 `ankiconnect`，避免覆盖用户 YAML。
  - 新增 `DeliveryStateService`（`asyncio.Lock` 防并发探测风暴、10s TTL、`force` 强刷），追踪 `mode_source`（`env` / `yaml` / `default`）。
  - `hybrid` 在线走直推、离线自动切换 APKG 导出通道且进料自动按本地历史去重（免 503 并提示）；`ankiconnect` 模式仍保持 503 拦停，`apkg` 模式保持零探测。
  - 前端新增 `useDeliveryChannel`（`hybrid` 下可见时 30s 轮询 + `focus`/`visibilitychange` 重探），顶栏自适应显示 `Hybrid · 直推` / `Hybrid · APKG`，通道切换时弹出提示，抽屉输出模式改为只读状态卡（`PUT /api/config` 忽略 `delivery_mode` 并返回 warning）。
- **统一 `ModelSchemaResolver`**：
  - 统一预览（`/api/anki/preview-template`）、导出（`ApkgExporter`）与 CLI（`inspect-anki --export-schema` / `anki-schema`）三端模板解析，实时拉取自动原子缓存至 `./data/anki_schema/<slug>.json`。
  - 区分 `preview` 与 `export` 两套优先级：只要拿到真实 `model_id`，导出绝不混用简化 `preview` 卡面，彻底消除桌面/离线导出 `.apkg` 导入 Anki 后产生克隆笔记类型的问题。
- **傻瓜化 CLI 快捷命令（保留全部旧命令）**：
  - 新增 `setup`（含 `--demo` 一键安装内置无版权示例库）、`start`、`doctor`、`adapt`、`check`、`anki-schema` 六个日常快捷命令，支持语种子目录识别、幂等增量建库、保注释原子写盘与一键固化自定义模板 Schema。
- **L1_JSON 标准契约收口、逃生舱语义化排版与示例词库迁移**：
  - 确立严格 Pydantic 契约 `StandardJsonlEntry`（`ankiloom_jsonl_v1`，`extra="forbid"`），彻底移除 `tier_l1.py` 中脆弱的第三方 JSON 方言运行时猜测逻辑。
  - 新增 `ankiloom dict import-jsonl <path> --dict-id <id> [--mount]` 标准入库命令，并统一收口 `index` / `inspect-dict` / `setup`：逐行强校验（错行记录行号与原因跳过，0 有效行绝不覆写已有健康索引），同步建立 `headword` 与 `aliases`（假名/变体）索引，本地相对 `audio_path` 归一为 `local://`。
  - 后端为 `L1_JSON` 词条在右栏「原词典排版（逃生舱）」即时渲染适配深/浅色主题的语义化纯 HTML（词头、语种与 `tags` 徽标、检索别名、发音与试听链接、按词性分组的释义与例句、`notes` 补充及底部默认折叠的原始 JSON 查看块），全量转义防 XSS。
  - 将内置无版权双语示例词典迁移至仓库 `assets/demo/demo_en.jsonl`（10 词）与 `demo_ja.jsonl`（9 词，含假名别名索引），同步 `Dockerfile` 与前端示例词一键填入及按需合成单词 TTS。
- **文档体系重构**：
  - 重写 `README.md`，新增 `docs/getting-started.md`、`docs/cli.md`、`docs/agent-setup-playbook.md` 与 `docs/JSONL_SCHEMA.md`（含 LLM 第三方词典转换脚本 Prompt 模板及释义级标签设计边界说明），全面刷新各专题指南、配置模板与系统设计规范。

## V1.5 — 双输出模式、纯标准库 `.apkg`、随手投递 API、可选安全门禁与移动端 PWA

- `AnkiLoom_Basic` 扩展为 11 字段规范（新增 `POS`/`Extra`/`ID` 与固定 `ANKILOOM_BASIC_MODEL_ID`）。
- 新增纯标准库 `.apkg` 导出引擎（导出即 `SYNCED` + 保留最近 N 批历史供防断网重下）与 `delivery_mode`（`ankiconnect` / `apkg` / `hybrid`）。
- 新增随手投递接口 `POST /api/intake/capture`（适配 iOS 快捷指令与脚本）与可选单口令门禁 `ANKILOOM_API_TOKEN`（含沙箱资源路径票据、音频 HTTP Range 206 与 `?mt=` 作用域票据）。
- 完成顶栏去噪与溢出菜单、`< 1024px` 底部拇指操作栏、PWA 清单、多阶段 `Dockerfile` 与 `docker-compose.yml`，以及后台预热乐观 CAS 锁与 DOM 感知音标-音频配对。

## V1.4 — 义项-例句联动、独立 `pos` 字段与声明式自维护字段

- 新增 `sense_key` 绑定同块结构化义项与例句，支持置顶打标与「仅看所选义项」防空屏筛选。
- 新增独立可选 `selected_fields.pos` 字段（模板映射时自动关闭释义词性前缀，勾选义项自动同步去重词性）。
- 新增声明式 `anki.mappings.<lang>.editable_extra_fields` 默认折叠编辑区与 Re-loom 防覆盖只读/二次空值守卫。

## V1.3 / V1.3.1 — 结构化义项、模块级独立调度、一词多卡与 Re-loom 音频保护

- 新增结构化 `DefinitionCandidate`、多词条 `<hr>` 隔离、嵌套剥离与默认折叠限量装配器。
- 新增 `module_modes` 模块级独立调度、同 IPA 多口音聚合胶囊与行内 IPA 编辑框。
- 解耦 `headword_field` 与 UID 首字段，新增 `dedup_mode: strict|warn|off`、`allow_duplicate` 与同词头拆新卡（`clone`）。
- Re-loom 支持合并例句拆分、`anki://` 原卡音频试听/透传与一键恢复原卡。
- 修复 `anki` 单段热重载预览联动、TTS 音色原生 `<select>` 全量预设与「打开原词典」幂等回调。

## V1.2 — 三栏响应式工作台、声明式 `field_transforms`、逃生舱资源与诊断 CLI

- 上线桌面三栏全视口单屏布局、明暗主题切换、逃生舱配套 CSS/JS 安全代理与自定义 Anki 模板实景预览。
- 上线声明式 `field_transforms` 封板与配置指纹派生缓存键（单本词典修改精准失效缓存）。
- 上线持久化分模块按需补充/撤回、队列删除/清理跳过、TTS 正式预览接口，以及 `inspect-dict`/`dump-raw --compact`/`ai-brief`/`test-parse`/`inspect-anki` 诊断工具链。

## V1.0 / V1.1 — 核心工作台与多源分语种词典引擎

- 实现纯 Python 流式 MDict 解析器、Raw SQLite 只读索引、L1/L2/L3 三层提取与 SQLite WAL 并发基线。
- 实现只读 `.xlsx`/`.csv`/粘贴进料、双层 SSOT 去重、键盘流审卡、Re-loom 白名单返工摘旗与单向快照导出。
- 升级为分语种多源四步调度（`always`/`fallback`/`on_demand`）与右侧滑出式保注释热重载配置抽屉。
