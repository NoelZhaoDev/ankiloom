# 零基础上手指南（Getting Started）

本指南带你从零完成环境安装、词典挂载、第一次制卡、AI 适配词典选择器以及接入自己的 Anki 模板。每一步都标明了**预期看到的结果**。

> **终端参数提示**：凡文件路径、模板名或词头包含**中文/日文、空格、括号**，务必用英文双引号 `"..."` 包裹。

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

## 第 2 步：整理词典目录并运行 `setup`（无本地词典可跳过）

AnkiLoom 不附带版权词典，支持你自有的 MDict（`.mdx`/`.mdd`）和结构化 JSONL（Kaikki / Yomitan）词典。

推荐按语种建子目录（如 `en/`、`ja/`），每本词典独立一个文件夹以防配套 CSS/JS 互相覆盖：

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

> 如果词典目录没有 `en/`/`ja/` 子目录，可传 `--lang en`（或 `--lang ja`）指定归属语种。

**预期看到**：
1. 自动从 `config.template.yaml` 与 `.env.example` 生成本地 `config.local.yaml` 和 `.env`（若已存在则保留原文件不动）。
2. 自动识别语种子目录、跳过图片大卷 MDD、把词典构建为 `./data/dicts/<id>.sqlite`。
3. `.jsonl` 词典自动以 `L1_JSON` + `always` 启用；尚未适配选择器的 `.mdx` 词典自动以 `L2_CSS` + `on_demand` + 空 `selectors` 挂载（右栏「原词典排版」`R` 立即可用），并自动生成 `./data/ai_brief_<id>.txt` 供下一步适配。
4. 再次运行 `uv run ankiloom setup "./MyDicts"` 时，已建好的索引会秒级跳过（`skipped_up_to_date`），绝不重复挂载。

---

## 第 3 步：一键体检并启动工作台

先跑一次体检确认环境与配置正常：

```bash
uv run ankiloom doctor
```

**预期看到**：显示 `Config : OK`、`uv : OK`、`Anki`（在线为 `OK`，离线且在 `hybrid` 模式为 `WARN` 并提示将自动走 APKG 导出）、`TTS : OK` 及已挂载词典状态。

启动工作台：

```bash
uv run ankiloom start
```

> 想用同一局域网下的手机浏览器访问本机服务？加上 `--host 0.0.0.0`：`uv run ankiloom start --host 0.0.0.0`。

**预期看到**：
- 首次运行且 `frontend/dist` 缺失或过期时，自动执行 `npm ci && npm run build`。
- 桌面 Anki 在线且 `auto_provision: true` 时，幂等创建 `AnkiLoom::EN` / `AnkiLoom::JA` 牌组与 `AnkiLoom_Basic`（11 字段）笔记类型。
- 终端打印本机地址 `http://127.0.0.1:8766` 及局域网手机访问提示。

---

## 第 4 步：完成你的第一次制卡

1. 浏览器打开 `http://127.0.0.1:8766`。
2. 观察顶栏状态徽标：
   - 桌面 Anki 开着 → 绿点 **`Hybrid · 直推`**，主按钮为 **「推送至 Anki」**；
   - 桌面 Anki 关着 → 蓝点 **`Hybrid · APKG`**，主按钮自动变为 **「导出 APKG」**（无需改任何配置）。
3. 点击顶栏 **「+ 导入」**，在纯文本粘贴框输入几行生词（支持 `Tab` 分隔语境提示）：
   ```text
   ephemeral	from reading
   serendipity	happy accident
   ```
   点击导入。
4. 在中栏审卡：
   - 点击音标胶囊或按 **`W`** 试听单词发音；
   - 按 **`1`–`5`** 选择例句并试听（无原声例句会自动合成 Edge-TTS，也可原地编辑文本与音色）；
   - 按 **`R`** 查看右栏「原词典排版」逃生舱，按 **`P`** 查看「Anki 实景预览」；
   - 按 **`Enter`**（或在输入框内按 `Cmd/Ctrl + Enter`）确认放行并自动跳到下一词。
5. 审完后点击右上角主按钮：
   - **直推通道**：音频自动按内容哈希上传，卡片直接写入 Anki；
   - **APKG 通道**：下载 `.apkg` 文件，直接双击（桌面）或「用 Anki 打开」（手机）导入即可。

---

## 第 5 步：用 AI 适配你的 `.mdx` 词典选择器（可选）

`setup` 刚挂载的 `.mdx` 词典默认 `selectors: {}`，因此只有右栏原词典视图可用。想让中栏自动提取音标、原声、结构化义项与例句，只需 3 步：

```bash
# 1. 为指定词典生成 ~10KB 的精简 AI 提示词包（无需手填路径）
uv run ankiloom adapt "learner_en"
```

2. 打开生成的 `./data/ai_brief_learner_en.txt`，全选粘贴给任意 AI（ChatGPT / DeepSeek / Claude 等），把 AI 返回的 `selectors` 与 `field_transforms` 粘贴到 `config.local.yaml`（或网页右上角 **设置抽屉 → 高级 YAML** 点击「校验并保存」热重载），顺手把 `trigger_mode` 改为 `"always"`。
3. 运行验收命令（不传词时自动跨步抽取 3 个代表词）：

```bash
uv run ankiloom check "learner_en" --json
```

**预期看到**：每条样本词 `found: true`、`diagnostics: []`，`pronunciations`/`definitions`/`examples` 抽取干净，带音频的条目 `mdd_exists: true`。

详见 **[词典适配与 AI 协作指南](dictionary-adaptation.md)**。

---

## 第 6 步：接入你自己的 Anki 模板（可选）

如果你不想用内置 `AnkiLoom_Basic`，而是想向自己已有的自定义笔记类型（如 `MyVocab`）写入卡片：

1. 打开桌面 Anki，查看精确字段名：
   ```bash
   uv run ankiloom inspect-anki --model "MyVocab"
   ```
2. 在 `config.local.yaml` 中将 `anki.auto_provision` 设为 `false`，在 `anki.mappings.en` 中配置 `deck`、`note_type`、需要 AnkiLoom 接管的 `fields` 以及返工白名单 `reloom_updatable_fields`。
3. **模板对齐**：
   - 在桌面连着 Anki 时，AnkiLoom 会自动实时拉取真实 `model_id`、完整字段顺序、模板与 CSS 并缓存到 `./data/anki_schema/`，无论是实景预览还是导出 `.apkg` 都零克隆；
   - 若准备把配置同步到云端 / Docker，在桌面运行一条命令固化 schema：
     ```bash
     uv run ankiloom anki-schema --lang en
     ```
     **预期看到**：导出 `./data/anki_schema/<模板名>.json` 并自动以保注释方式写回 `anki.mappings.en.schema_file`。

详见 **[自定义 Anki 模板接入指南](anki-template-guide.md)**。
