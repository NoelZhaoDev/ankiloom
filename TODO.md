# AnkiLoom 后续迭代待办清单（TODO）

> 注：
> - V1.2（M1–M3）已完成逃生舱配套 CSS/JS、YAML 热重载自动缓存失效与重聚合、按需补充持久化分模块回退、声明式正则清洗/CEPD18 `/` 补全、导出快照指定目录、TTS 正式预览接口、例句混排、队列删除/折叠、暗色色板适配及自定义 Anki 模板实景预览；
> - V1.3（M1–M4+）已完成结构化义项提取/双解切换与默认折叠限量装配器、词典多词条 `<hr>` 隔离与嵌套剥离、模块级独立调度/优先级（`module_modes`）与同 IPA 聚合胶囊/行内微调，以及解耦 `headword_field` 与 UID 首字段、`dedup_mode: strict|warn|off`、`allow_duplicate` 透传与同词头拆新卡（Clone）；
> - V1.3.1（P0 体验修补）已完成：① 网页修改 YAML `anki` 段热重载与统一实景预览联动（内置/自定义模板统一走 `/preview-fields` + 沙箱 iframe）；② 设置抽屉 TTS 音色改为全量 `<select>` + 扩充 Edge-TTS 预设 +「自定义音色...」入口；③ 义项截断栏「打开原词典」改为幂等打开回调 `onEnsureRawHtmlOpen` 不再误关右栏。

---

## P0：体验缺陷修复（已完成）

### 1. ~~网页修改 YAML 仅改动 `anki` 配置时的热重载与实景预览联动~~（已完成）
- **修复结果**：`ReferencePane` 统一让所有模板来源（`builtin` / `anki` / `config`）均走 `POST /api/proposals/{id}/preview-fields` 并通过沙箱 `<iframe>`（含轻量自适应高度）渲染，同步纳入 `previewTemplate`、`configRevision`、`ipaDraft` 刷新依赖并在顶栏实时展示 `deck`；后端 `AppContainer.reload_config` 与端到端测试已核验 `deck`、`fields`、`note_type`、`preview`、`reloom_flag`、`dedup_mode`、`reloom_updatable_fields` 均 100% 即时热重载。

### 2. ~~设置抽屉 TTS 音色下拉仅显示当前已配音色~~（已完成）
- **修复结果**：`SettingsDrawer` Tab 1 已移除 `<datalist>` 改为原生 `<select>` 全量列出预设音色（扩充至 14 个英/美/澳音色与 2 个日语常用 Edge-TTS Neural 男女声，并同步中栏例句 TTS 编辑器标签），末尾提供「自定义音色...」入口按需展开自由输入框。

### 3. ~~义项截断栏「打开原词典」按钮在右栏已开启时误关闭右栏~~（已完成）
- **修复结果**：新增幂等打开回调 `handleEnsureRawHtmlOpen`（`setReferenceTab('raw'); setRightPaneOpen(true)`）并透传至 `DefinitionBuilder`，右栏已打开时点击不再误关；快捷键 `R` 与词头栏「原词典 R」按钮仍保持开关切换。

---

## P1：核心工作流增强（V1.4 候选）

### 4. 勾选结构化义项与例句候选池联动排序 / 筛选
- **现状**：`L2CssParser` 的 `sense_block` 与 `L1JsonParser` 的 `senses` 均在同一块内提取义项与例句，但尚未打通关联键。
- **规划方向**：为 `DefinitionCandidate` 与 `ExampleCandidate` 增量添加可选 `sense_key`（向下兼容旧缓存）；用户在 `DefinitionBuilder` 勾选义项后，例句池默认将匹配例句**优先置顶**并打标，同时提供「仅看所选义项例句」轻量切换开关（避免无例句义项导致列表空屏）。

### 5. 支持将 `pos` 作为独立可选字段制卡
- **现状**：`pos` 目前仅用于前端义项筛选与释义文本前缀，尚未暴露为 `selected_fields.pos` 供 Anki 模板独立映射。
- **规划方向**：
  - `SelectedFields` 增量新增可选 `pos: str = ""`（`AnkiLoom_Basic` 零改动，自定义模板可写 `POS: "{{ selected_fields.pos }}"`）；
  - 首次解析与勾选义项时自动同步去重后的词性并支持轻改；
  - 在 `DefinitionBuilder` 提供「释义是否附带词性前缀」开关（若当前模板已映射 `selected_fields.pos` 可自动默认关闭前缀，避免重复）。

### 6. 允许在 AnkiLoom 中可选编辑用户自维护字段（如 `Notes` / 词源 / 助记）
- **现状**：用户目前需在推送后切到桌面/移动端 Anki 补充个人笔记或词源字段，多端切换较繁琐。
- **规划方向（严守 SSOT 与防覆盖铁律）**：
  - 在 `anki.mappings.<lang>` 下新增声明式可选项 `editable_extra_fields`（存入 `selected_fields.extra`，缺省不配置则前端不展示，零拥挤）；
  - 中栏提供**默认折叠**的自维护字段编辑区；
  - `reloom_updatable_fields` 默认仍排除 `Notes`；仅当用户显式将其加入白名单时，Re-loom 拉取阶段必须先从 Anki 反填旧卡原文再允许增量编辑，杜绝空值覆盖历史手写笔记。

---

## P2：界面减负与工具链打磨（中长期探索）

### 7. 工作台视觉去噪与按钮减负
- **现状**：随着 V1.1–V1.3 功能叠加，顶栏、词头区、按需补充栏与例句标题栏按钮较多（如按需词典开关在独立横条与各模块标题栏重复出现），整体略显拥挤。
- **优化方向**：在严守单屏无路由红线前提下做渐进式披露——合并重复的按需补充入口、将低频操作（拆新卡、快照、清理等）收敛进更克制的次级菜单或轻量图标，让中栏重新聚焦「词头 + 释义 + 1–5 例句」。

### 8. 面向 AI Coding Agent 的「仅指定词典目录」全链路一键接入指令
- **现状**：当前 `docs/dictionary-adaptation.md` 中的 Agent 提示词默认用户已手动跑完 `inspect-dict` 与 `index` 建库。
- **待优化方向**：补充一条只需用户提供本地词典目录路径的端到端 Agent 规范指令，让 Agent 自动完成「扫描目录 → `inspect-dict` 识别音频/图片分卷 → `index` 建库 → `ai-brief` 抽样 → 写入 `config.local.yaml` → `test-parse --json` 验收」全流程。
