# AnkiLoom 后续迭代待办清单（TODO）

> 注：原 `TODO.md` 中的 7 项后端与前后端联动需求（逃生舱配套 CSS/JS、YAML 热重载自动缓存失效与重聚合、按需补充持久化分模块回退、声明式正则清洗/CEPD18 `/` 补全、导出快照指定目录、TTS 正式预览接口、例句混排后端配置项）以及队列删除/折叠、暗色色板适配、自定义 Anki 模板实景预览均已于 V1.2（M1–M3）全部完成并补齐测试。

---

## 待探索的产品与交互设计项

### 1. 释义微调窗口的非简单粗暴合并方案
- **现状**：目前后端聚合器将最高优先级词典的前 3 条释义以 `"; "` 拼接预填进纯文本 `textarea`（前端已加高至 5 行以便编辑，且 `candidates.definition_items` 已具备每条释义的 `source_dict` / `source_label` 来源元信息）。
- **待探索方向**：
  - 按词典来源、词性（POS）展示结构化义项候选卡片，支持勾选/取消勾选、拖拽排序或一键插入至编辑区；
  - 支持「英英释义 / 双解译文」快捷切换或并列对照，避免多词典简单拼接造成文本冗长杂乱。

### 2. 解耦「词头」与「唯一 ID」，支持一词多卡与独立 UID 首字段
- **痛点**：部分用户的自定义 Anki 模板首字段为无关唯一 ID（如 UUID/时间戳），或日语假名/英语多义词需要将同一词头按不同语境/义项拆成多张卡片；当前 `dedup_field` 同时承担去重与 Re-loom 读词头职责、进料按 `(lang, headword_norm)` 强去重且 `addNote` 固定 `allowDuplicate: False`。
- **规划方向**（底层 `proposals.proposal_id`、`dict_cache.db` 与 `anki_note_id` 追踪已兼容，仅需薄边界改造）：
  - 在 `AnkiMappingConfig` 中解耦 `headword_field`（默认从 `mapping.fields` 引用 `selected_fields.headword` 的字段自动反推，兼容首字段为 `ID: "{{ proposal.proposal_id }}"` 的模板返工查词）；
  - 新增 `dedup_mode: strict | warn | off`（默认 `strict` 保持向后兼容；`warn` 模式允许导入同词头不同语境条目并在审卡页提示「Anki 已有 N 张同词头卡片」）与 `allow_duplicate` 透传至 `AnkiConnectClient.add_note`；
  - 在工作台中栏增加轻量「同词头拆新卡（Clone）」操作，复用已缓存候选池立即生成第二张提案卡片。

### 3. 面向 AI Coding Agent 的「仅指定词典目录」全链路一键接入指令
- **现状**：当前 `docs/dictionary-adaptation.md` 中的 Agent 提示词默认用户已手动跑完 `inspect-dict` 与 `index` 建库。
- **待优化方向**：补充一条只需用户提供本地词典目录路径的端到端 Agent 规范指令，让 Agent 自动完成「扫描目录 → `inspect-dict` 识别音频/图片分卷 → `index` 建库 → `ai-brief` 抽样 → 写入 `config.local.yaml` → `test-parse --json` 验收」全流程。
