# 零基础上手指南（Getting Started）

本指南带你从零完成环境安装、词典挂载（或无词典示例体验）、第一次制卡、AI 适配词典选择器以及接入自己的 Anki 模板。每一步都标明了**预期看到的结果**。

> **终端参数提示**：凡文件路径、笔记类型名或词头包含**中文/日文、空格、括号**，务必用英文双引号 `"..."` 包裹。
>
> **使用 AI Coding Agent 一键代劳**：如果你本地使用 Claude Code / Cursor / Antigravity 等编程 Agent，可直接把 **[AI Agent 全自动配置手册](agent-setup-playbook.md)** 发给它，由 Agent 主动访谈你的需求、完成建库/适配/模板接入与全链路验收。
>
> **界面与语种支持说明**：当前工作台界面与文档以**简体中文**为主；架构上支持配置任意语种词典，但现阶段仅针对 **英语（`en`）** 与 **日语（`ja`）** 真实词典与制卡流程做过充分实测，其他语种在自动抽样、词性排版或默认音色上可能存在未覆盖的边界情况，欢迎反馈共建。

---

## 第 1 步：准备基础环境

| 工具 | 是否必需 | 安装方式 |
| :--- | :--- | :--- |
| **`uv`（含 Python 3.13+）** | 必需 | macOS/Linux：`curl -LsSf https://astral.sh/uv/install.sh \| sh`；macOS 也可 `brew install uv` |
| **Node.js 20+** | 首次构建前端必需 | `brew install node` 或从 [nodejs.org](https://nodejs.org/) 安装 |
| **Anki Desktop + AnkiConnect** | 桌面直推必需（纯 `.apkg` 可不装） | 打开 Anki → `工具 → 插件 → 获取插件` → 输入 **`2055492159`** → 重启 Anki |
| **`ffmpeg`** | 可选 | 仅当词典 `.mdd` 含 `.spx`/`.aac` 音频时需要（macOS：`brew install ffmpeg`） |

克隆仓库并安装 Python 依赖：

```bash
git clone https://github.com/NoelZhaoDev/AnkiLoom.git
cd AnkiLoom
uv sync
```

**预期看到**：`uv` 在项目内自动创建 `.venv/` 并安装全部依赖，不污染系统 Python。

---

## 第 2 步：准备词典并运行 `setup`（二选一）

AnkiLoom 不附带版权商业词典，原生支持你自有的 MDict（`.mdx`/`.mdd`）和符合 [AnkiLoom 标准 JSONL 契约](JSONL_SCHEMA.md) 的结构化 `.jsonl` 词典。

### 方式 A：挂载你自己的本地词典（推荐）

请先按**语种代码**建一级子目录（如 `en/`、`ja/`），每本词典独立放进一个二级文件夹以防配套 CSS/JS 互相覆盖：

```text
MyDicts/
├── en/
│   ├── learner_en/
│   │   ├── learner_en.mdx
│   │   ├── learner_en.mdd
│   │   └── learner.css          # 可选：逃生舱自动加载配套样式
│   └── pron_guide/
│       ├── pron_guide.mdx
│       └── pron_guide.mdd
└── ja/
    └── ja_core.jsonl            # L1 结构化词典，免写选择器
```

运行一条命令完成初始化、扫描、建库与挂载：

```bash
uv run ankiloom setup "./MyDicts"
```

> **什么时候需要加 `--lang`？**
> - 目录已按 `en/`、`ja/` 等语种子目录整理好 → **不要加 `--lang`**，系统自动按子目录名归组。
> - 目录里只有平铺的词典文件、没有语种子目录 → 加 `--lang en`（或 `--lang ja`）指定兜底归属语种。

**预期看到**：
1. 自动从 `config.template.yaml` 与 `.env.example` 生成本地 `config.local.yaml` 和 `.env`（已有则原样保留，绝不覆写模板）。
2. 自动识别语种子目录、智能跳过纯图片大卷 MDD、构建索引至 `./data/dicts/<id>.sqlite`。
3. `.jsonl` 词典自动以 `L1_JSON` + `always` 启用；新挂载的 `.mdx` 词典先以 `L2_CSS` + `on_demand` + 空 `selectors` 挂载（右栏「原词典排版」`R` 立即可用），并**自动生成 `./data/ai_brief_<id>.txt`** 供第 5 步直接适配。
4. 再次运行 `uv run ankiloom setup "./MyDicts"` 时，已建好的索引秒级跳过（`skipped_up_to_date`），绝不重复挂载。

### 方式 B：暂无本地词典，先用内置示例词典跑通体验

如果你手头还没有 `.mdx` 或 `.jsonl` 词典，想先完整体验制卡、双解义项、例句联动与 TTS 发音闭环，运行一条命令即可安装内置无版权双语示例词典：

```bash
uv run ankiloom setup --demo
```

**预期看到**：自动初始化 `config.local.yaml`，在 `./data/dicts/` 生成 `demo_en.sqlite` 与 `demo_ja.sqlite` 并以 `L1_JSON` + `always` 挂载完毕（无需写选择器）。打开网页「+ 导入」弹窗时，系统也会自动展示以下内置示例词供一键填入：

| 语种 | 内置词典 ID | 全部内置可查词头（共 19 词，同时支持变体/假名别名检索如 `あいまい` → `曖昧`） |
| :--- | :--- | :--- |
| **英语 (`en`)** | `demo_en` | `ephemeral`、`serendipity`、`ubiquitous`、`resilient`、`pragmatic`、`meticulous`、`eloquent`、`nuance`、`alleviate`、`catalyst` |
| **日语 (`ja`)** | `demo_ja` | `刹那`、`曖昧`、`木漏れ日`、`余韻`、`繊細`、`斬新`、`本質`、`調和`、`俯瞰` |

> **发音提示**：内置示例词典（源文件位于 `assets/demo/`）不含版权录音，审卡时例句会自动通过 Edge-TTS 合成读音；如需为无原声音频的单词补配发音，可点击音标区右侧的 **`合成单词 TTS`** 按钮（按需自选，绝不覆盖真实词典原声）。日后有了自己的词典后，随时再运行 `uv run ankiloom setup "./MyDicts"` 并在网页右上角设置抽屉中关闭或移除示例词典即可。

> **自制或转换第三方 JSON 词典**：如果你有 Kaikki / Yomitan / CSV 等自定义词典源，可参考 [标准 JSONL 契约](JSONL_SCHEMA.md)（内附一键 LLM 转换脚本提示词）转为标准 `.jsonl` 后，运行 `uv run ankiloom dict import-jsonl "./my_dict.jsonl" --dict-id "my_dict" --mount` 校验入库。即使完全不挂载词典，工作台也支持手填释义 + 按 `G` 键 AI 造句（需配置 Ollama 或云端 LLM）+ Edge-TTS 语音制卡。

---

## 第 3 步：一键体检并启动工作台

先跑一次体检确认环境与配置正常：

```bash
uv run ankiloom doctor
```

**预期看到**：显示 `Config : OK`、`uv : OK`、`Anki`（在线为 `OK`，离线且在 `hybrid` 模式为 `WARN` 并提示将自动走 APKG 导出）、`TTS : OK` 及已挂载词典状态。

> **老 Anki 用户防污染提示（推荐先切测试 Profile）**：
> `uv run ankiloom start` 在桌面 Anki 在线且 `anki.auto_provision: true`（默认）时，会自动向当前打开的 Anki 配置表写入 `AnkiLoom::EN` / `AnkiLoom::JA` 牌组和 `AnkiLoom_Basic`（11 字段）笔记类型。
> - **想隔离体验**：在桌面 Anki 菜单点击 **「文件 → 切换配置表（Switch Profile）」** 新建一个临时档案（如 `AnkiLoom-Test`）后再启动；
> - **不想改动 Anki**：保持桌面 Anki 关闭，直接体验 **`Hybrid · APKG`** 离线导出；
> - **准备直接接入自己已有模板**：请先完成 [第 6 步](#第-6-步接入你自己的-anki-模板可选) 把 `anki.auto_provision` 设为 `false`。

启动工作台：

```bash
uv run ankiloom start
```

> **仅当需要同一局域网下的手机浏览器访问本机服务时**，才加 `--host 0.0.0.0`：`uv run ankiloom start --host 0.0.0.0`（本机使用无需加任何参数，仅监听 `127.0.0.1:8766`）。

**预期看到**：
- 首次运行且 `frontend/dist` 缺失或过期时，自动执行 `npm ci && npm run build`。
- 终端打印本机地址 `http://127.0.0.1:8766` 及局域网手机访问提示。

---

## 第 4 步：完成你的第一次制卡

1. 浏览器打开 `http://127.0.0.1:8766`。
2. 观察顶栏状态徽标：
   - 桌面 Anki 开着 → 绿点 **`Hybrid · 直推`**，主按钮为 **「推送至 Anki」**；
   - 桌面 Anki 关着 → 蓝点 **`Hybrid · APKG`**，主按钮自动变为 **「导出 APKG」**（无需改任何配置）。
3. 点击顶栏 **「+ 导入」**，在纯文本粘贴框输入几行生词（支持 `Tab` 分隔语境提示；如使用 `--demo` 可直接输入下方示例词）：
   ```text
   ephemeral	from reading
   serendipity	happy accident
   ```
   点击导入（日语可切换语种为 `ja` 后输入 `刹那`、`曖昧`）。
4. 在中栏审卡：
   - 点击音标胶囊或按 **`W`** 试听单词发音；
   - 勾选/微调释义，按 **`1`–`5`** 选择例句并试听（无原声例句会自动合成 Edge-TTS，也可原地编辑文本与音色）；
   - 按 **`R`** 查看右栏「原词典排版」逃生舱，按 **`P`** 查看「Anki 实景预览」；
   - 按 **`Enter`**（或在输入框内按 `Cmd/Ctrl + Enter`）确认放行并自动跳到下一词。
5. 审完后点击右上角主按钮：
   - **直推通道**：音频自动按内容哈希上传，卡片直接写入 Anki；
   - **APKG 通道**：下载 `.apkg` 文件，直接双击（桌面）或「用 Anki 打开」（手机）导入即可。

---

## 第 5 步：用 AI 适配你的 `.mdx` 词典选择器（可选）

`setup` 刚挂载的 `.mdx` 词典默认 `selectors: {}`，因此只有右栏「原词典排版」可用。想让中栏自动提取音标、原声、词性、结构化义项与例句，只需 3 步：

### 1. 直接打开第 2 步自动生成的 AI 提示词包
第 2 步运行 `setup "./MyDicts"` 时，系统**已经**为每本新挂载的 `.mdx` 自动生成了 `./data/ai_brief_<dict_id>.txt`（终端输出末尾会列出全部文件路径），**不需要重复运行 `adapt`**。

> 仅当你对自动抽取的样本词不满意（想通过 `--word "record"` 指定特定词头）或为旧词典重新生成时，才运行：
> ```bash
> uv run ankiloom adapt "learner_en"
> ```

### 2. 发给 AI 并把返回内容粘贴到正确位置
打开 `./data/ai_brief_<dict_id>.txt`，全选发给任意 AI（ChatGPT / DeepSeek / Claude / Kimi 等）。把 AI 返回的配置粘贴到 `config.local.yaml`（或在网页右上角 **设置抽屉 → 高级 YAML** 粘贴并点击「校验并保存」热重载）。

**请务必区分两个容易贴错缩进的配置块**：
- **`selectors` 与 `field_transforms`**（单本词典的提取与清洗规则）：缩进在 `dictionaries.<lang>.sources[]` 对应的 **`- id: "<dict_id>"` 条目内部**，同时按需把 `trigger_mode` 改为 `"always"`（主力词典）或保留 `"on_demand"`（专项词典）。
- **`field_priority`**（多词典的展示与预填优先级排序）：位于 **`dictionaries.<lang>` 下、与 `sources:` 完全同级**，**切勿缩进到 `- id:` 内部**！
  - 如果该语种**只有 1 本词典**：四个列表都可以直接填 `["<dict_id>"]`（或留空默认按 `sources` 顺序）；
  - 如果有**多本词典**：按你的偏好先后追加排序（如 `ipa: ["pron_guide", "learner_en"]`），或者**留空不动，直接打开网页右上角「设置抽屉 → 快捷配置」可视化拖拽调整优先级并保存**。

粘贴位置对照示意：

```yaml
dictionaries:
  en:
    sources:
      - id: "learner_en"
        label: "英汉学习词典"
        enabled: true
        tier: "L2_CSS"
        trigger_mode: "always"          # 主力词典改为 "always"
        raw_sqlite_path: "./data/dicts/learner_en.sqlite"
        selectors:                      # ← 贴在这里（缩进在 - id 内部）
          entry_head: "..."
          ipa: "..."
          pos: "..."
          definition: "..."
        field_transforms:               # ← 若 AI 返回了清洗规则，也贴在 - id 内部
          ipa:
            inherit_previous: true
    field_priority:                     # ← 与 sources 同级！切勿缩进到 - id 内部
      ipa: ["learner_en"]               # 多本词典时按偏好追加，如 ["pron_guide", "learner_en"]
      word_audio: ["learner_en"]
      definition: ["learner_en"]
      examples: ["learner_en"]
```

### 3. 运行确定性验收
不传词头时会自动跨步抽取 3 个代表词并核验 MDD 音频存在性：

```bash
uv run ankiloom check "learner_en" --json
```

**预期看到**：每条样本词 `found: true`、`diagnostics: []`，`pronunciations`/`definitions`/`examples` 抽取干净，带音频的条目 `mdd_exists: true`。若有告警，把输出 JSON 贴回给 AI 通常 1 轮即可修正。

详见 **[词典适配与 AI 协作指南](dictionary-adaptation.md)**。

---

## 第 6 步：接入你自己的 Anki 模板（可选）

如果你不想用内置 `AnkiLoom_Basic`，而是想向自己已有的自定义 **笔记类型（Note Type）**（如 `MyVocab`）写入卡片：

1. 打开桌面 Anki，查询精确牌组名、笔记类型名与字段名：
   ```bash
   uv run ankiloom inspect-anki
   uv run ankiloom inspect-anki --model "MyVocab"
   ```
   > 这里的 `--model` 指的是 Anki 的 **笔记类型 / Note Type**（在 Anki 顶部菜单「工具 → 管理笔记模板」里看到的名称，它决定了一张卡片在指定牌组里使用的字段列表、卡面模板与 CSS 样式）。
2. 在 `config.local.yaml` 中将 `anki.auto_provision` 设为 `false`，在 `anki.mappings.en` 中配置 `deck`、`note_type`、需要 AnkiLoom 接管的 `fields` 以及返工白名单 `reloom_updatable_fields`（也可使用 [自定义模板指南里的 1-Shot 提示词](anki-template-guide.md#五让-ai-帮你生成映射1-shot-提示词模板) 让 AI 一键生成）。
3. **模板自动对齐与云端固化**：
   - **本机桌面（`hybrid` / `ankiconnect`）**：**零额外步骤**。只要桌面 Anki 在线过一次，AnkiLoom 会自动拉取真实 `model_id`、完整字段顺序、卡面模板与 CSS 并缓存到 `./data/anki_schema/`，实景预览与离线导出 `.apkg` 都零克隆；
   - **独立云端 / Docker 部署**：在桌面开着 Anki 运行一次固化命令：
     ```bash
     # 默认读取 config.local.yaml 中 anki.mappings.<default_lang>.note_type 并回写 schema_file
     uv run ankiloom anki-schema
     # 如需固化日语映射（或其他语种），用 --lang 指定对应映射分组：
     uv run ankiloom anki-schema --lang ja
     # 如需临时导出指定笔记类型（不依赖配置中的 note_type），可显式加 --model：
     uv run ankiloom anki-schema --lang en --model "MyVocab"
     ```
     **预期看到**：终端明确打印解析到的笔记类型与来源，导出 `./data/anki_schema/<模板名>.json` 并自动以保注释双引号方式写回 `anki.mappings.<lang>.schema_file`。

详见 **[自定义 Anki 模板接入指南](anki-template-guide.md)**。
