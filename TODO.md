# AnkiLoom 后续迭代待办清单（TODO）

本文档记录在「前端三栏响应式布局重构」阶段梳理出的**涉及后端逻辑、API 契约变更或需进一步产品设计探索**的事项，留待后续迭代专项处理。

---

## 一、后端 API 与词典引擎改造项

### 1. `raw_html` 逃生舱加载词典目录配套 CSS / JS 与静态资源
- **现状问题**：当前 `GET /api/proposals/{id}/raw-html` 仅返回纯 HTML 字符串，沙箱 `<iframe>` 未加载词典目录（如 `RealDict/LDOCE6EC/lm6.css`、`lm6.js`、`RealDict/DJS202304/DJS.css`、`RealDict/cepd18/cepd18.css`）下的配套样式与脚本，导致原词典还原度不足。
- **涉及文件**：`src/ankiloom/config.py`、`src/ankiloom/api/routes.py`、`src/ankiloom/dict_engine/raw_index.py`
- **建议方案**：
  - 在 `DictionarySourceConfig` 中增加可选 `assets_dir` / `css_files` / `js_files` 字段（或自动扫描 `raw_sqlite_path` / `.mdx` 同级目录与 `.mdd` 内的 `.css`/`.js`/图片资源）。
  - 新增安全只读端点（例如 `GET /api/dicts/{dict_id}/assets/{asset_path:path}`，严格防路径穿越），并在返回给逃生舱前重写相对 `href` / `src`（及将 `sound://` 链接代理到 `/api/media/stream`）或在 `<iframe>` 内受控注入 CSS/JS。

### 2. 配置热重载后已解析词条缓存失效与自动重聚合
- **现状问题**：在侧滑抽屉中修改 YAML（如调整 `selectors`、开关某本词典或修改 `field_priority`）并热重载后，对当前已处于 `ENRICHED` 状态的词条再次查询时仍停留在旧解析结果。
- **根因定位**：
  1. `src/ankiloom/api/routes.py` 中 `GET /api/proposals/{id}` 仅对 `status == PENDING` 的提案执行 `enrich_proposal`，对已 `ENRICHED` 提案仅调用 `sync_on_demand_options`，未重跑聚合。
  2. `src/ankiloom/dict_engine/aggregator.py` 查询 `dict_cache.db` 时仅按 `(source.id, headword, source.parser_version)` 命中缓存；若用户修改了 `selectors` / `tier` / `regex_preserve_audio` 而未手动递增 `parser_version`，仍会命中旧的单词典缓存。
- **建议方案**：
  - 将 `selectors`、`tier`、`regex_preserve_audio` 的确定性短哈希并入缓存键（或自动派生效验版本），使选择器变动自动失效对应单本词典缓存，同时不影响其他未改动的词典缓存。
  - 新增轻量重聚合接口（如 `POST /api/proposals/{id}/reaggregate` 或 `GET /api/proposals/{id}?reaggregate=true`），或在配置热重载后按需刷新待审队列的候选池（注意严格保护用户已手动编辑过的 `selected_fields`）。

### 3. 按需补充（`on_demand`）服务端分模块控制与持久化回退 API
- **现状问题**：当前 `POST /api/proposals/{id}/enrich/{dict_id}` 会一次性将该词典的发音、释义、例句全部永久写入 `workbench.db`，无撤回接口；且 `CardProposal.candidates.definitions` 为纯 `list[str]`，缺少 `source_dict` / `source_label` 来源元信息。本次前端已在会话内实现了按模块（发音 / 释义 / 例句）独立开关与回退，但整页刷新后状态无法跨刷新持久化。
- **涉及文件**：`src/ankiloom/models.py`、`src/ankiloom/dict_engine/aggregator.py`、`src/ankiloom/api/routes.py`
- **建议方案**：
  - 为 `POST /api/proposals/{id}/enrich/{dict_id}` 增加可选 `fields: list["pronunciations" | "definitions" | "examples"]` 参数。
  - 新增 `DELETE /api/proposals/{id}/enrich/{dict_id}`（支持 `fields` 参数）用于从提案候选池持久化移除指定词典对应模块数据。
  - 将 `candidates.definitions` 升级为结构化候选对象（含 `text`、`source_dict`、`source_label`），方便前后端统一溯源与筛选。

### 4. 剑桥发音 18（CEPD18）IPA 伪元素 `/` 符号清洗与补全
- **现状问题**：CEPD18 原始词典 HTML 中音标前后的 `/` 符号是通过 CSS `::before` / `::after` 伪元素渲染的，BeautifulSoup 提取纯文本后丢失斜杠包裹，影响与其他词典音标格式的一致性。
- **涉及文件**：`src/ankiloom/dict_engine/tier_l2.py`、`src/ankiloom/config.py`
- **建议方案**：
  - 在 `L2CssParser` 音标清洗步骤中增加规范化逻辑（或支持词典级配置项如 `ipa_delimiters: "/"`）：当 `system == "ipa"` 且提取值非空、未以 `/` 或 `[` 包裹时，自动清洗多余空白并补全标准 `/.../` 分隔符。

### 5. 导出快照支持用户指定输出目录（配置参数作为默认目录）
- **现状问题**：`SnapshotExporter.export_xlsx()` 已具备 `export_dir` 参数，但 `POST /api/snapshot/export` 当前不接收请求体参数，且 `GET /api/config` 未暴露 `storage.snapshot_export_dir`。
- **涉及文件**：`src/ankiloom/api/routes.py`、`src/ankiloom/config_manager.py`、`frontend/src/components/TopBar.tsx`
- **建议方案**：
  - 扩展 `POST /api/snapshot/export` 接收可选 JSON 体 `{ "export_dir": "..." }`（缺省回退至 `config.storage.snapshot_export_dir`），并校验目标路径可写性。
  - 在 `GET /api/config` 中返回 `storage.snapshot_export_dir`，前端点击「导出快照」时弹出轻量路径确认/选择框（预填配置默认目录），或提供直接浏览器下载（File System Access API / `GET /api/snapshot/download`）。

### 6. 无真人发音例句的手动编辑与指定 TTS 音色后端正式接口
- **现状问题**：本次前端已通过复用 `/api/media/stream?uri=tts://...&fallback_text=...` 与 `PATCH /api/proposals/{id}` 实现了无真人音频例句的原地编辑、换音色试听与卡片落库，但属于对现有媒体流契约的轻量复用，编辑结果不会回写更新 `candidates.examples` 原条目。
- **涉及文件**：`src/ankiloom/api/routes.py`、`src/ankiloom/media/tts.py`
- **建议方案**：
  - 新增 `POST /api/tts/preview`（接收 `{ text, lang, voice }` 返回音频流及确定性 `tts://` URI）。
  - 扩展 `PATCH /api/proposals/{id}`，支持可选 `tts_voice` 及同步更新对应 `example_id` 候选句文本与音频 URI。

### 7. 例句混合排序服务端配置化（可选）
- **现状问题**：前端已默认支持按词典来源 Round-Robin 混合排序（并可一键切换回「按词典分组」），但后端 `aggregator.py` 首次预选首条例句仍按 `field_priority.examples` 顺序排列。
- **涉及文件**：`src/ankiloom/dict_engine/aggregator.py`、`src/ankiloom/config.py`
- **建议方案**：在配置中增加可选 `example_sort_mode: "interleave" | "by_priority"`，保持后端默认预选与前端展示顺序一致。

---

## 二、产品与交互设计探索项

### 8. 释义微调窗口的非简单粗暴合并方案
- **现状**：目前后端聚合器将最高优先级词典的前 3 条释义以 `"; "` 简单拼接预填进纯文本 `textarea`（本次前端已将编辑框加高至 5 行以便编辑）。
- **待探索方向**：
  - 按词典来源、词性（POS）展示结构化义项候选卡片，支持勾选/取消勾选、拖拽排序或一键插入至编辑区；
  - 支持「英英释义 / 双解译文」快捷切换或并列对照，避免多词典简单拼接造成文本冗长杂乱。
