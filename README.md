# AnkiLoom

面向 Anki 用户的**本地制卡中台与键盘流极速审卡工作台**。打通「生词进料 → 多词典与原声聚合 → 键盘挑例句微调 → 单向推送 Anki」的极简闭环。

![Python 3.13+](https://img.shields.io/static/v1?label=Python&message=3.13%2B&color=3776AB&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/static/v1?label=Backend&message=FastAPI%20%2B%20SQLite&color=009688&logo=fastapi&logoColor=white)
![React + Tailwind v4](https://img.shields.io/static/v1?label=Frontend&message=React%20%2B%20Tailwind%20v4&color=38BDF8&logo=react&logoColor=white)
![License: MIT](https://img.shields.io/static/v1?label=License&message=MIT&color=green)

---

## 为什么做 AnkiLoom？

用 Anki 背单词时，最耗神的不是复习，而是**制卡**：翻三本词典对音标、抠真人发音、挑自然例句、贴进模板，还得担心同步覆盖自己手写的助记。AnkiLoom 用极简架构解决这件事：

- **Anki 是唯一真理源（SSOT）**：支持**桌面 AnkiConnect 直推 + 橙旗旧卡返工（Re-loom）+ 只读快照**，也支持**云端容器 + 移动端 `.apkg` 打包导出 + 随手投递 API（iOS 快捷指令 / 脚本）**。**永不回写你的 Excel/CSV**，也**严禁覆盖**你在 Anki 里手写的个人笔记字段。
- **配置驱动、隐私隔离**：自带纯 Python 流式 MDict 解析器（零 C 扩展，不解包 GB 级 `.mdd`），词典规则、字段优先级、LLM/TTS 路由与 Anki 模板映射全部由本地 `config.local.yaml` 驱动，支持在网页右侧抽屉实时热重载。
- **单屏极速工作台（桌面三栏 + 移动 PWA）**：单进程单端口运行，零 Redis/Celery 等重型依赖；桌面端全键盘流审卡，移动端底部拇指操作栏 + PWA 主屏安装，随时随地制卡。

---

## 界面演示

### 三栏响应式工作台（亮色 + Anki 实景预览）
左栏展示待审队列与进度，中栏一键试听/点选音标与例句并按需补充专项词典，右栏实时渲染 Anki 正反面卡面（支持自定义模板与日/夜间预览）：

![AnkiLoom 三栏工作台亮色视图](docs/assets/workbench-light.png)

<details>
<summary>查看更多演示：暗色主题 + 原词典排版逃生舱、右侧滑出配置与连通性自检抽屉</summary>

#### 暗色主题 + 原词典排版逃生舱（支持加载配套 CSS/JS 与 `sound://` 试听）
![AnkiLoom 暗色主题与原词典逃生舱](docs/assets/workbench-dark-raw.png)

#### 右侧滑出式配置抽屉（可视化调整 + 原始 YAML 编辑 + 一键连通性自检 + 保注释热重载）
![AnkiLoom 右侧配置与自检抽屉](docs/assets/settings-drawer.png)

</details>

> 注：以上演示均基于开源合成示例词典渲染，不包含任何第三方版权词典内容。

---

## 5 分钟快速上手（零配置开箱体验）

不挂载任何本地词典也可以先跑通完整流程（默认自带 Edge TTS 发音兜底、支持纯文本进料与自动初始化 `AnkiLoom_Basic` 模板）。

### 环境准备

| 依赖 | 要求 | 说明 |
| :--- | :--- | :--- |
| **Python & uv** | Python 3.13+、`uv` | 强制使用 `uv` 隔离项目沙箱（[安装 uv](https://docs.astral.sh/uv/getting-started/installation/)） |
| **Node.js** | Node.js 20+ | 首次构建前端静态页面（构建后由 FastAPI 单端口托管） |
| **Anki Desktop** | 安装 **AnkiConnect** 插件 | Anki 菜单 `工具 → 插件 → 获取插件`，输入代码 **`2055492159`** 后重启 Anki |
| **ffmpeg**（可选） | 系统 `PATH` 可见 | 仅当私有 `.mdd` 含 `.spx` / `.aac` 音频时需要，用于按需转码 MP3 |
| **Ollama / 云端 LLM**（可选） | OpenAI 兼容接口 | 仅用于 `G` 键 AI 现编例句与 `L3_LLM` 杂乱词典提取 |

### 启动步骤

```bash
# 1. 克隆仓库并安装 Python 依赖（自动创建本地 .venv）
git clone https://github.com/NoelZhaoDev/AnkiLoom.git
cd AnkiLoom
uv sync

# 2. 构建前端静态产物（每次修改 frontend/src/ 后需重新执行）
cd frontend && npm install && npm run build && cd ..

# 3. 可选：创建本地私有配置与环境变量文件（均已被 .gitignore 严格忽略）
cp config.template.yaml config.local.yaml
cp .env.example .env

# 4. 确保桌面端 Anki 已打开（默认自动创建 AnkiLoom::EN / JA 牌组与 AnkiLoom_Basic 模板，绝不覆盖已有模板）
uv run ankiloom init-anki

# 5. 启动单进程工作台服务
uv run ankiloom serve
```

浏览器打开 **`http://127.0.0.1:8766`** 即可开始使用。首次进入建议点击右上角齿轮图标打开配置抽屉，点击 **「测试所有连接」** 确认 AnkiConnect、TTS、LLM 与词典索引全部绿灯。

---

## 完整使用流程

```mermaid
flowchart LR
    A["1. 挂载词典（可选）<br/>inspect-dict → index → test-parse"] --> B["2. 进料 / 拉取旧卡<br/>Excel / CSV / 粘贴 / Anki flag:2"]
    B --> C["3. 键盘流极速审卡<br/>1-5 选句 · W/Space 听音 · Enter 放行"]
    C --> D["4. 单向推送 Anki<br/>上传媒体 · 写入卡片 · 返工自动摘旗"]
    D --> E["5. 按需导出快照<br/>只读 .xlsx 冷备份"]
```

### 第一步：准备并挂载本地词典（可选）

AnkiLoom 不附带任何版权词典，支持挂载你自有的 MDict（`.mdx`/`.mdd`）或结构化 JSONL（Kaikki/Wiktionary/Yomitan）词典：

> **终端命令提示**：文件路径、显示名称、模板名或词头若包含**中文/日文、空格、括号**等字符，务必用英文双引号 `"..."` 包裹；词典 `--id` 请使用纯英文/数字/下划线（如 `my_dict`）。

```bash
# 1. 建库前预检：确认格式/压缩/MDD分卷内容及是否需要 ffmpeg
uv run ankiloom inspect-dict "/path/to/your_dict.mdx"

# 2. 构建只读 Raw Layer SQLite 索引（如需跳过纯图片大卷，可用 --mdd 指定音频卷）
uv run ankiloom index "/path/to/your_dict.mdx" --out "./data/dicts/my_dict.sqlite"

# 3. 一键生成精简 AI 提示词包（自动挑 2 个精简代表词 + DOM 瘦身至 ~10KB + 内置模板，可直接贴给网页 AI）
uv run ankiloom ai-brief "./data/dicts/my_dict.sqlite" --id my_dict --label "我的词典" --lang en

# 4. 把 AI 生成的 YAML 贴入 config.local.yaml（或网页配置抽屉）后，用命令确定性验收
uv run ankiloom test-parse "my_dict" "apple" "record" --json
```

> **不想自己看 HTML 写 CSS 选择器？直接交给任意 AI！**
> 详见 **[词典适配、CSS 选择器与 AI 协作规范接口](docs/dictionary-adaptation.md)**，同时提供**普通网页对话框一键包（ChatGPT / DeepSeek / Claude）**与 **AI Coding Agent 自动闭环**两条路线。

### 第二步：生词进料与旧卡返工

点击顶栏 **「+ 导入/粘贴」** 或 **「拉取返工旗标」**：

- **表格只读导入（`.xlsx` / `.csv`）**：默认约定 3 列——`headword`（必填）、`lang`（可选，缺省取默认语种）、`context_hint`（可选，词性/语境提示，默认同步带入 `Notes`）。其余任意自定义列（如 `source`、`level`）会原样存入 `raw_row` 供 Anki 模板调用。读取严格只读，绝不改动原文件。
- **纯文本批量粘贴**：每行 `词头` 或 `词头<Tab>语境提示`（输入框支持直接按 `Tab` 插入制表符，也兼容直接从 Excel/网页表格复制粘贴）。
- **双层去重（SSOT）**：Anki 在线时，自动按「本地活跃队列 ∪ Anki 实时牌组」去重（在 Anki 中删过的旧卡可直接重导）；Anki 离线时默认提醒先开启 Anki，也可显式确认按本地历史兜底去重。
- **旧卡返工（Re-loom）**：复习时在 Anki 手机/桌面端给不满意的卡片打**橙旗（`flag:2`）**，回到工作台点击 **「拉取返工旗标」** 即可批量拉回重选例句与音频，推送时仅更新白名单字段并自动摘旗。

### 第三步：键盘流极速审卡

| 快捷键 | 功能 | 说明 |
| :--- | :--- | :--- |
| **`1` – `5`** | 选中对应例句并立即试听 | 无原声例句在开启 TTS 时自动合成，也支持原地编辑试听 |
| **`Space`** | 重播当前选中例句音频 | 无例句音时回退播放单词音 |
| **`W`** | 播放单词发音 | 切换英/美音标胶囊后即时播放 |
| **`[` / `]`** 或 **`←` / `→`** | 例句候选项翻页 | 多词典汇总例句分页浏览 |
| **`G`** | AI 现编 3 条语境例句 | 自动结合 `context_hint` 与释义生成 |
| **`R`** | 展开/聚焦「原词典排版」 | 逃生舱沙箱渲染原词典 HTML 与配套 CSS/JS |
| **`P`** | 聚焦「Anki 实景预览」 | 支持日/夜间切换与自定义 Anki 模板渲染 |
| **`Q`** | 折叠/展开左侧队列轨道 | 窄屏/专注审卡时释放横向空间 |
| **`↑` / `↓`** | 切换队列中的上一词/下一词 | 随时秒回查看或重审任意状态词条 |
| **`Enter`** | 确认放行并自动跳至下一词 | 焦点在输入框内时请用 **`Cmd/Ctrl + Enter`** 全局放行 |
| **`S`** | 跳过当前词 | 可从左栏随时点回，或一键清理所有跳过项 |
| **`Esc`** | 优先关闭弹窗/抽屉或退出编辑焦点 | 抽屉打开期间自动挂起所有审核快捷键 |

### 第四步：推送 Anki 与导出快照

- 点击顶栏 **「推送至 Anki」**：系统按内容 MD5 幂等上传音频（`storeMediaFile`），新建模式调用 `addNote`，返工模式严格按 `reloom_updatable_fields` 白名单调用 `updateNoteFields` 并自动清除旗标。
- 若遇到重复词（`E-ANKI-DUP`）或旧卡已删（`E-ANKI-404`），工作台会暂停该条并把「跳过 / 仅更新白名单 / 转为新卡重建」的选择权交给你。
- 点击 **「导出快照」**：单向拉取 Anki 牌组导出带时间戳的只读 `.xlsx` 表格到指定目录，用于全局检索或冷备份。

---

## 配置文件与专题指南

AnkiLoom 启动时按以下优先级加载配置：`--config` 参数 → `ANKILOOM_CONFIG` 环境变量 → `./config.local.yaml` → `./config.template.yaml` → 内置零配置默认值。修改配置既可直接编辑 `config.local.yaml`，也可在网页右上角 **设置抽屉** 中保存并**热重载**（保留 YAML 注释、自动按单本词典配置指纹失效旧缓存、绝不覆写 API Key）。

不同深度需求的详细文档如下：

| 文档 | 解决什么问题 |
| :--- | :--- |
| **[Docker 容器化部署与移动端随手制卡指南](docs/docker-and-mobile.md)** | 单容器桌面/云端部署、`.apkg` 导出与手机 Anki 导入、可选口令安全门禁、PWA 与 iOS 快捷指令接入 `/api/intake/capture` |
| **[完整配置参数手册](docs/configuration.md)** | `storage` / `runtime` / `auth` / `llm` / `tts` / `dictionaries` / `anki` 全部字段详解、`.env` 密钥注入与热重载机制 |
| **[词典适配、CSS 选择器与 AI 规范接口](docs/dictionary-adaptation.md)** | 怎么判断词典能不能用、如何写 `L2_CSS` 与 `field_transforms`、**以及让 AI 帮你自动写规则的标准接口与提示词** |
| **[自定义 Anki 模板局部接管指南](docs/anki-template-guide.md)** | 如何接入你自己已有的多字段 Anki 模板，**只让 AnkiLoom 接管核心字段而不碰你的手写笔记/截图/助记** |

---

## CLI 命令速查

所有命令均通过 `uv run ankiloom <command>` 执行：

| 命令 | 用途 |
| :--- | :--- |
| `uv run ankiloom serve [-c "config.local.yaml"] [--port 8766]` | 启动单进程工作台服务 |
| `uv run ankiloom init-anki [-c "config.local.yaml"]` | 幂等初始化默认 Anki 牌组与 `AnkiLoom_Basic` 笔记类型 |
| `uv run ankiloom inspect-dict "<dict.mdx \| dict.sqlite \| dict.jsonl>" [--json]` | 预检词典格式兼容性、压缩方式、MDD 分卷内容与 `ffmpeg` 需求 |
| `uv run ankiloom index "<dict.mdx \| dict.jsonl>" --out "./data/dicts/id.sqlite" [--mdd ... \| --no-mdd]` | 构建只读 Raw Layer SQLite 索引（流式低内存，不解包 `.mdd`） |
| `uv run ankiloom ai-brief "./data/dicts/id.sqlite" --id <id> --lang <lang> [--label "名称"]` | 一键生成含自动代表词 + DOM 瘦身 HTML + 1-Shot 模板的 AI 提示词包（默认保存至 `./data/`） |
| `uv run ankiloom dump-raw "./data/dicts/id.sqlite" "<headword>" [--compact] [-o "./data/tmp/sample.html"]` | 导出未受第三方软件污染的纯净原始 HTML（加 `--compact` 可自动折叠重复节点瘦身） |
| `uv run ankiloom test-parse "<dict_id>" "<word1>" ["<word2>" ...] [-c "config.local.yaml"] [--json]` | 用真实解析器验测选择器、`field_transforms` 与 MDD 音频命中 |
| `uv run ankiloom inspect-anki [--model "<NoteType>"] [--json]` | 只读查看本机 Anki 牌组、笔记类型、精确字段名与卡片模板名 |

---

## 常见问题（FAQ）

- **Q：为什么提示 `Anki 离线 (E-ANKI-OFF)`？**
  请确认桌面端 Anki 正在运行且已安装 AnkiConnect（默认监听 `http://127.0.0.1:8765`）。若在 macOS 上 Anki 后台被系统 App Nap 挂起，切回 Anki 窗口一次即可恢复；也可在配置抽屉点击「测试所有连接」排查。
- **Q：部分词典发音无法播放或降级为了 TTS？**
  老词典 `.mdd` 中常见 `.spx`（Speex）或原始 ADTS `.aac` 音频。安装 `ffmpeg`（如 macOS 执行 `brew install ffmpeg`）并确保在 `PATH` 中可见后，AnkiLoom 会自动按需转码为跨端兼容的 MP3 并缓存。
- **Q：如何避免把私有词典或 API Key 误提交到 Git？**
  仓库 `.gitignore` 已默认拦截 `config.local.yaml`、`.env`、`data/`、`*.mdx`、`*.mdd`、`*.sqlite`、`*.xlsx`、`*.csv`。API Key 建议写入 `.env` 并在 YAML 中以 `${ENV_LLM_API_KEY}` 引用。

---

## 版权声明与开源协议

- 本仓库**不包含、也不分发任何第三方商业词典数据、音频资源或个人词表**；所有自动化测试与演示截图均基于纯代码合成的无版权夹具。请合法使用您个人拥有授权的词典资源。
- 本项目基于 [MIT License](LICENSE) 开源。
