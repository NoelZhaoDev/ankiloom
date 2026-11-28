# AnkiLoom 后续迭代待办清单（TODO）

> 注：
> - V1.2（M1–M3）已完成逃生舱配套 CSS/JS、YAML 热重载自动缓存失效与重聚合、按需补充持久化分模块回退、声明式正则清洗/CEPD18 `/` 补全、导出快照指定目录、TTS 正式预览接口、例句混排、队列删除/折叠、暗色色板适配及自定义 Anki 模板实景预览；
> - V1.3（M1–M4+）已完成结构化义项提取/双解切换与默认折叠限量装配器、词典多词条 `<hr>` 隔离与嵌套剥离、模块级独立调度/优先级（`module_modes`）与同 IPA 聚合胶囊/行内微调，以及解耦 `headword_field` 与 UID 首字段、`dedup_mode: strict|warn|off`、`allow_duplicate` 透传与同词头拆新卡（Clone）；
> - V1.3.1（P0 体验修补）已完成：① 网页修改 YAML `anki` 段热重载与统一实景预览联动（内置/自定义模板统一走 `/preview-fields` + 沙箱 iframe）；② 设置抽屉 TTS 音色改为全量 `<select>` + 扩充 Edge-TTS 预设 +「自定义音色...」入口；③ 义项截断栏「打开原词典」改为幂等打开回调 `onEnsureRawHtmlOpen` 不再误关右栏。
> - V1.4（M1–M3，P1 核心工作流增强）已完成：① `sense_key` 义项-例句联动置顶/打标与「仅看所选义项」防空屏筛选；② 独立可选 `selected_fields.pos` 字段制卡、自动提取/勾选同步、行内编辑与模板映射自动关闭释义词性前缀；③ 声明式 `editable_extra_fields` 默认折叠自维护字段编辑区、Re-loom 白名单反填/只读锁定与二次防空覆盖守卫。
> - V1.5（M1–M4，云端/移动端随手制卡、容器化与 UI 减负）已完成：① `AnkiLoom_Basic` 扩展为 11 字段（补齐 `POS`、`Extra`、`ID` 与固定确定性 `model_id`）；② 引入 `anki.delivery_mode`（`ankiconnect`/`apkg`/`hybrid`）与纯标准库 `.apkg` 导出引擎（方案 A：导出即 `SYNCED` + 保留历史批次防丢重下，`apkg` 模式禁用 Re-loom 与免 503 本地去重）；③ 新增随手投递 API（`POST /api/intake/capture`）与可选单口令安全门禁（Bearer / `HttpOnly` Cookie）；④ 完成工作台视觉去噪、`< 1024px` 底部拇指操作栏与 PWA，以及多阶段 `Dockerfile` + `docker-compose.yml` 部署编排。

---

## P0：体验缺陷修复（已完成）

### 1. ~~网页修改 YAML 仅改动 `anki` 配置时的热重载与实景预览联动~~（已完成）
- **修复结果**：`ReferencePane` 统一让所有模板来源（`builtin` / `anki` / `config`）均走 `POST /api/proposals/{id}/preview-fields` 并通过沙箱 `<iframe>`（含轻量自适应高度）渲染，同步纳入 `previewTemplate`、`configRevision`、`ipaDraft` 刷新依赖并在顶栏实时展示 `deck`；后端 `AppContainer.reload_config` 与端到端测试已核验 `deck`、`fields`、`note_type`、`preview`、`reloom_flag`、`dedup_mode`、`reloom_updatable_fields` 均 100% 即时热重载。

### 2. ~~设置抽屉 TTS 音色下拉仅显示当前已配音色~~（已完成）
- **修复结果**：`SettingsDrawer` Tab 1 已移除 `<datalist>` 改为原生 `<select>` 全量列出预设音色（扩充至 14 个英/美/澳音色与 2 个日语常用 Edge-TTS Neural 男女声，并同步中栏例句 TTS 编辑器标签），末尾提供「自定义音色...」入口按需展开自由输入框。

### 3. ~~义项截断栏「打开原词典」按钮在右栏已开启时误关闭右栏~~（已完成）
- **修复结果**：新增幂等打开回调 `handleEnsureRawHtmlOpen`（`setReferenceTab('raw'); setRightPaneOpen(true)`）并透传至 `DefinitionBuilder`，右栏已打开时点击不再误关；快捷键 `R` 与词头栏「原词典 R」按钮仍保持开关切换。

---

## P1：核心工作流增强（V1.4 已完成）

### 4. ~~勾选结构化义项与例句候选池联动排序 / 筛选~~（已完成）
- **完成结果**：`DefinitionCandidate` 与 `ExampleCandidate` 增量新增可选 `sense_key`（向下兼容旧 `dict_cache.db`），`L2CssParser`（配置 `sense_block` 时）与 `L1JsonParser`（`senses` 块）按 `(dict_id, chunk_idx, sense_idx)` 绑定同块义项与例句，聚合跨典去重时保留/补全 `sense_key`；前端勾选义项后例句池自动将匹配例句置顶并标徽，支持「仅看所选义项 (N)」切换并在零匹配时自动回退全量列表防空屏。

### 5. ~~支持将 `pos` 作为独立可选字段制卡~~（已完成）
- **完成结果**：`SelectedFields` 增量新增可选 `pos: str = ""`（`AnkiLoom_Basic` 零改动），首次聚合自动按优先词典预填去重词性（`" / "` 拼接），勾选义项时自动同步并支持释义区行内轻改、实景预览联动与 Re-loom 反填；`DefinitionBuilder` 新增「词性前缀:开/关」开关，检测到当前语种模板映射了 `selected_fields.pos` 时自动默认关闭前缀避免重复。

### 6. ~~允许在 AnkiLoom 中可选编辑用户自维护字段（如 `Notes` / 词源 / 助记）~~（已完成）
- **完成结果**：`anki.mappings.<lang>` 新增声明式可选 `editable_extra_fields`（缺省为空前端零渲染），默认 `Notes` 模板向后兼容升级为 `{{ selected_fields.extra.notes or raw_row.notes or proposal.context_hint or '' }}`；中栏新增默认折叠 `ExtraFieldsEditor` 并与右侧实景预览实时联动；`reloom_updatable_fields` 默认仍排除 `Notes`（前端锁定只读、后端白名单拦截），仅显式加入白名单后允许基于 Anki 反填旧卡原文增量编辑，并增加推送前二次防空覆盖守卫。

---

## P2：界面减负与工具链打磨（中长期探索）

### 7. ~~工作台视觉去噪与按钮减负~~（已完成 · V1.5）
- **完成结果**：顶栏收敛为「导入 + 动态主输出按钮（`推送至 Anki` / `导出 APKG`）+ `⋯ 更多` 溢出菜单（收纳返工拉取、快照、APKG 导出历史、主题切换与退出锁定）+ 设置」；中栏移除各模块标题栏重复的按需词典开关（统一收敛至单行按需补充条）、精简词头按钮与释义提示文案；`< 1024px` 移动端自动隐藏桌面键帽并新增底部固定拇指操作栏、改用 `h-dvh` 与 PWA 主屏支持。

### 8. 面向 AI Coding Agent 的「仅指定词典目录」全链路一键接入指令
- **现状**：当前 `docs/dictionary-adaptation.md` 中的 Agent 提示词默认用户已手动跑完 `inspect-dict` 与 `index` 建库。
- **待优化方向**：补充一条只需用户提供本地词典目录路径的端到端 Agent 规范指令，让 Agent 自动完成「扫描目录 → `inspect-dict` 识别音频/图片分卷 → `index` 建库 → `ai-brief` 抽样 → 写入 `config.local.yaml` → `test-parse --json` 验收」全流程。
