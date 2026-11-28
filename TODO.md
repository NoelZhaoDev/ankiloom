# AnkiLoom 后续迭代待办清单（TODO）

> 注：
> - V1.2（M1–M3）已完成逃生舱配套 CSS/JS、YAML 热重载自动缓存失效与重聚合、按需补充持久化分模块回退、声明式正则清洗/CEPD18 `/` 补全、导出快照指定目录、TTS 正式预览接口、例句混排、队列删除/折叠、暗色色板适配及自定义 Anki 模板实景预览；
> - V1.3（M1–M4）已完成原 TODO 第 1 项（结构化义项提取/双解切换与默认折叠、限量截断的义项装配器）与第 2 项（解耦 `headword_field` 与 UID 首字段、支持 `dedup_mode: strict|warn|off`、`allow_duplicate` 透传与同词头拆新卡 Clone）。

---

## 待探索的产品与交互设计项

### 1. 面向 AI Coding Agent 的「仅指定词典目录」全链路一键接入指令
- **现状**：当前 `docs/dictionary-adaptation.md` 中的 Agent 提示词默认用户已手动跑完 `inspect-dict` 与 `index` 建库。
- **待优化方向**：补充一条只需用户提供本地词典目录路径的端到端 Agent 规范指令，让 Agent 自动完成「扫描目录 → `inspect-dict` 识别音频/图片分卷 → `index` 建库 → `ai-brief` 抽样 → 写入 `config.local.yaml` → `test-parse --json` 验收」全流程。
