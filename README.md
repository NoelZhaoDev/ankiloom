# AnkiLoom

面向 Anki 用户的**智能混合输出制卡中台与键盘流极速审卡工作台**。打通「生词进料 → 多词典与原声聚合 → 键盘挑例句微调 → 自动直推桌面 Anki 或导出 `.apkg`」的极简闭环。

![Python 3.13+](https://img.shields.io/static/v1?label=Python&message=3.13%2B&color=3776AB&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/static/v1?label=Backend&message=FastAPI%20%2B%20SQLite&color=009688&logo=fastapi&logoColor=white)
![React + Tailwind v4](https://img.shields.io/static/v1?label=Frontend&message=React%20%2B%20Tailwind%20v4&color=38BDF8&logo=react&logoColor=white)
![License: MIT](https://img.shields.io/static/v1?label=License&message=MIT&color=green)

---

## 界面演示

![AnkiLoom 三栏工作台亮色视图](docs/assets/workbench-light.png)

<details>
<summary>查看更多演示：暗色主题 + 原词典排版逃生舱、右侧配置与自检抽屉</summary>

#### 暗色主题 + 原词典排版逃生舱（沙箱加载配套 CSS/JS 与 `sound://` 试听）
![AnkiLoom 暗色主题与原词典逃生舱](docs/assets/workbench-dark-raw.png)

#### 右侧滑出式配置抽屉（可视化调度 + 原始 YAML 编辑 + 一键自检 + 保注释热重载）
![AnkiLoom 右侧配置与自检抽屉](docs/assets/settings-drawer.png)

</details>

> 演示界面均基于开源合成示例词典渲染，不包含任何第三方版权词典内容。

---

## 3 步快速上手

> 环境要求：**Python 3.13+ & [`uv`](https://docs.astral.sh/uv/getting-started/installation/)**、**Node.js 20+**（首次自动构建前端），桌面直推需 Anki 安装 **AnkiConnect** 插件（代码 `2055492159`）。完整手把手教程见 **[零基础上手指南](docs/getting-started.md)**；如果你使用本地 AI Coding Agent（Claude Code / Cursor / Antigravity），可直接把 **[AI Agent 全自动配置手册](docs/agent-setup-playbook.md)** 喂给 Agent，由它全程访谈需求、完成配置与验收。

```bash
# 1. 安装依赖（自动创建隔离的 .venv）
uv sync

# 2. 初始化配置并挂载词典（二选一）：
#    方式 A（推荐，已有本地词典）：按语种分目录放置 ./MyDicts/en/<词典文件夹>/...、./MyDicts/ja/... 后运行
uv run ankiloom setup "./MyDicts"
#    方式 B（暂无本地词典 / 想先体验）：一键加载内置无版权英/日示例词典（含 ephemeral / serendipity / 刹那 等）
uv run ankiloom setup --demo

# 3. 启动工作台（自动构建前端，Anki 在线时自动初始化默认牌组与模板）
uv run ankiloom start
```

> **首次体验防打扰提示**：`uv run ankiloom start` 在桌面 Anki 在线且 `anki.auto_provision: true`（默认）时，会自动在当前 Anki 配置表中幂等创建 `AnkiLoom::EN` / `AnkiLoom::JA` 牌组与 `AnkiLoom_Basic` 笔记类型（不会修改你已有的牌组与模板）。如果你想保持主力 Anki 集合绝对干净，建议先在桌面 Anki 点击 **「文件 → 切换配置表（Switch Profile）」** 新建一个测试档案体验，或先关闭桌面 Anki 以 **`Hybrid · APKG`** 离线模式无侵入试用；对接自有模板见 **[自定义 Anki 模板接入指南](docs/anki-template-guide.md)**。

浏览器打开 **`http://127.0.0.1:8766`** 即可开始制卡。默认 `hybrid` 智能模式会每 30 秒及切回窗口时自动探测桌面 Anki：**Anki 开着自动直推，关掉自动切为导出 `.apkg`**，零手动切换。

---

## 三种使用场景

输出通道由 **`config.local.yaml` 中的 `anki.delivery_mode`** 或 **环境变量 / `.env` 中的 `ANKILOOM_DELIVERY_MODE`** 控制（优先级：`ANKILOOM_DELIVERY_MODE` > `config.local.yaml` > 默认 `"hybrid"`，详见 **[通道行为矩阵](docs/configuration.md#8-anki--智能输出通道与模板映射)**）。

| 场景 | 推荐配置方式 | 体验亮点 | 详细教程 |
| :--- | :--- | :--- | :--- |
| **桌面 + 手机两者兼用（默认）** | `config.local.yaml` 保持 `anki.delivery_mode: "hybrid"`（`.env` 中 `ANKILOOM_DELIVERY_MODE` 留空） | 桌面开 Anki 自动显示 **「Hybrid · 直推」**，关掉 Anki 自动切为 **「Hybrid · APKG」**，自定义模板自动缓存真实 `model_id` 杜绝导入克隆 | [零基础上手指南](docs/getting-started.md) |
| **桌面主力（严格直推本机 Anki）** | `config.local.yaml` 设 `anki.delivery_mode: "ankiconnect"`（或 `.env` 设 `ANKILOOM_DELIVERY_MODE=ankiconnect`） | 强制实时 SSOT 去重（Anki 离线时拦停提醒开启）、一键直推、橙旗（`flag:2`）旧卡返工（Re-loom，绝不覆盖手写笔记）、只读 `.xlsx` 快照备份 | [配置参数手册](docs/configuration.md#8-anki--智能输出通道与模板映射) |
| **云端 / NAS / 手机随手制卡** | Docker `.env` 设 `ANKILOOM_DELIVERY_MODE=apkg`（公网部署配合 `ANKILOOM_API_TOKEN`） | 零 AnkiConnect 探测、手机 PWA 单手审卡 + 底部拇指栏、iOS 快捷指令直连 `/api/intake/capture` 随手投递、打包标准 `.apkg`（含原声/TTS）导入手机 Anki | [Docker 与移动端指南](docs/docker-and-mobile.md) |

---

## 常用 CLI 命令（6 个记住就够用）

所有命令均通过 `uv run ankiloom <command>` 执行；完整参数表与 9 个高级底层命令见 **[CLI 完整命令参考](docs/cli.md)**。

| 常用命令（直接可复制） | 一句话用途 | 适用场景与常用可选参数 |
| :--- | :--- | :--- |
| `uv run ankiloom setup "<词典目录>"` | 初始化 `config.local.yaml`、建词典索引、挂载并自动生成 AI 适配提示词包 | 首次配置或新增本地词典时运行（重复运行幂等秒跳）。目录已按 `en/`、`ja/` 分级时**无需参数**；未分语种子目录时加 `--lang en` 指定兜底语种；无本地词典体验直接用 `uv run ankiloom setup --demo` |
| `uv run ankiloom start` | 自动构建前端、初始化 Anki 并启动工作台 | 日常本机启动（默认仅监听 `127.0.0.1:8766`）。**仅当需要同局域网手机访问时**加 `--host 0.0.0.0`；端口冲突时加 `--port 8767` |
| `uv run ankiloom doctor` | 一键体检 `uv` / `node` / `ffmpeg` / 配置 / 词典 / Anki / LLM / TTS | 首次启动前检查或遇到报错排障时运行；加 `--json` 输出结构化诊断结果发给 AI 排错 |
| `uv run ankiloom adapt "<dict_id>"` | 按词典 ID 重新生成精简 AI 适配提示词包 | **`setup` 新挂载的 `.mdx` 已自动生成，无需重复运行**；仅当你想指定特定样本词（`--word "record"`）或为已有旧词典重生成时使用 |
| `uv run ankiloom check "<dict_id>"` | 确定性验收 `selectors` / `field_transforms` 与 MDD 音频命中 | 粘贴完 AI 生成的选择器后验收（不传词自动跨步抽 3 词；也可后跟具体词头，加 `--json` 供 AI 迭代修正） |
| `uv run ankiloom anki-schema` | 固化本机真实 Anki 笔记类型 Schema 至 `./data/anki_schema/` 并写回配置 | **仅在使用自定义 Anki 模板且需云端/离线导出 `.apkg` 时运行**。默认按 `runtime.default_lang` 读取 `config.local.yaml` 中对应 `note_type`；其他语种传 `--lang ja`，临时指定笔记类型传 `--model "<笔记类型名>"` |

---

## 桌面键盘流快捷键

| 快捷键 | 功能 | 快捷键 | 功能 |
| :--- | :--- | :--- | :--- |
| **`1` – `5`** | 选对应例句并立即试听 | **`R`** | 展开/收起「原词典排版」逃生舱 |
| **`Space`** | 重播例句音频（无则播单词音） | **`P`** | 聚焦「Anki 实景预览」（日/夜间） |
| **`W`** | 重播单词发音 | **`Q`** | 折叠/展开左侧队列轨道 |
| **`[` / `]`** 或 **`←` / `→`** | 例句候选项翻页 | **`↑` / `↓`** | 切换队列上一词/下一词 |
| **`G`** | AI 现编 3 条语境例句 | **`S`** | 跳过当前词 |
| **`Enter`** / **`Cmd/Ctrl+Enter`** | 确认放行并下一词 | **`Esc`** | 关闭抽屉/弹窗或退出输入焦点 |

---

## 文档导航

| 文档 | 内容说明 |
| :--- | :--- |
| **[零基础上手指南](docs/getting-started.md)** | 安装依赖、整理词典目录（或 `--demo` 体验与完整示例词表）、`start` → 第一次制卡 → 粘贴 AI 选择器与 `check` 验收 → 接入自定义模板 |
| **[AI Agent 全自动配置手册](docs/agent-setup-playbook.md)** | 专为 Claude Code / Cursor / Antigravity 等 Agent 编写的 SOP：喂给 Agent 即可自动访谈需求、建库适配词典、接入自定义 Anki 模板并验收交付 |
| **[CLI 完整命令参考](docs/cli.md)** | 6 个常用命令 + 9 个高级命令的参数表、适用边界与常见错误排查 |
| **[完整配置参数手册](docs/configuration.md)** | `storage` / `runtime` / `auth` / `llm` / `tts` / `dictionaries` / `anki` 全部配置项、模式优先级与热重载机制 |
| **[词典适配与 AI 协作指南](docs/dictionary-adaptation.md)** | 格式/音频兼容性、配置项对比表、`L2_CSS` 选择器与 `field_transforms` 契约、网页 AI 与 Coding Agent 自动闭环流程 |
| **[标准 JSONL 词典导入契约](docs/JSONL_SCHEMA.md)** | `L1_JSON` 标准 `.jsonl` 字段规范（含 `aliases` 别名索引与右栏语义化预览）、`dict import-jsonl` 命令及 LLM 转换提示词模板 |
| **[自定义 Anki 模板接入指南](docs/anki-template-guide.md)** | 四类字段边界矩阵、配置项精确对比、防覆盖白名单、1-Shot AI 映射提示词与云端 `anki-schema` 固化 |
| **[Docker 容器与移动端随手制卡](docs/docker-and-mobile.md)** | 智能 `hybrid` / `apkg` 容器部署、安全门禁、PWA 主屏安装与 iOS 快捷指令接入 |
| **[系统设计规范](doc/SPEC_v1.md)** · **[变更日志](CHANGELOG.md)** | V1.6 架构契约、状态机、异常矩阵与版本演进记录 |

---

## 语言支持说明与版权协议

- **界面语言与语种实测边界**：当前工作台界面与文档以**简体中文**为主；架构上支持配置任意语种代码（`en`、`ja`、`de`、`fr` 等），但现阶段仅对 **英语（`en`）** 与 **日语（`ja`）** 真实词典与制卡流程做过充分实测，暂不保证对其他小语种的开箱完美适配，欢迎通过 Issue / PR 反馈与共建。
- **版权声明**：本仓库**不包含、也不分发任何第三方商业词典数据、音频资产或个人词表**；内置 `--demo` 示例词典、所有自动化测试与演示截图均由原创无版权代码生成。请合法使用个人拥有授权的词典资源。
- **开源协议**：本项目基于 [MIT License](LICENSE) 开源。
