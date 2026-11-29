# CLI 完整命令参考

所有命令均通过 `uv run ankiloom <command>` 在项目隔离环境中执行。查看实时帮助请运行 `uv run ankiloom --help` 或 `uv run ankiloom <command> --help`。

> **引号规范**：路径、笔记类型名、词典显示名或词头含空格、中文/日文或括号时，务必用英文双引号 `"..."` 包裹。

---

## 一、常用快捷命令（日常 99% 场景）

### 1. `setup` — 一键初始化与词典建库挂载（支持 `--demo`）

```bash
# 方式 A：扫描本地词典目录（推荐目录已按 en/、ja/ 分子目录，此时无需传 --lang）
uv run ankiloom setup "<词典目录>"

# 方式 B：暂无本地词典，一键加载内置无版权英/日示例词典体验全流程
uv run ankiloom setup --demo
```

自动完成：初始化 `config.local.yaml` 与 `.env`（已有则跳过，绝不覆盖 `config.template.yaml`）→ 递归扫描 `.mdx`/`.jsonl`/`.ndjson` → 识别语种子目录（`en/`、`ja/` 等）→ 预检并跳过图片大卷 MDD → 增量构建 SQLite 索引 → 保注释全双引号原子挂载至 `config.local.yaml`（记录 `storage.dict_dir` 与配套 `assets_dir`）→ 为新挂载的 `.mdx` **自动生成 AI 提示词包 `./data/ai_brief_<id>.txt`**。

| 参数 | 类型 | 默认值 | 适用场景与说明 |
| :--- | :--- | :--- | :--- |
| `DICT_DIR` | `Path \| None` | `None` | 本地词典根目录路径（使用 `--demo` 时可省略） |
| `--demo` | `bool` | `false` | **无本地词典时使用**：内置构建并挂载无版权 `demo_en` / `demo_ja` 示范词典 |
| `--lang`, `-l` | `str` | `runtime.default_lang` | **仅当词典目录未按 `en/`、`ja/` 分子目录时指定**，作为兜底语种；已分子目录时不要传 |
| `--reindex` | `bool` | `false` | 强制重建所有 SQLite 索引（默认已最新则秒跳） |
| `--config`, `-c` | `Path` | `config.local.yaml` | 目标配置文件路径 |

**常见错误**：
- `Dictionary directory not found`：检查路径是否存在及是否用双引号包裹含空格路径。
- `Skipping unsupported MDX`：词典为 LZO 压缩或 DRM 加密，需先转换为 zlib 压缩 MDict v2.0。

---

### 2. `start` — 一键构建并启动工作台

```bash
# 日常本机使用（仅监听 127.0.0.1:8766，安全不暴露局域网）
uv run ankiloom start

# 仅当需要同一局域网下的手机浏览器访问时加 --host 0.0.0.0
uv run ankiloom start --host 0.0.0.0
```

自动检查 `frontend/dist` 是否缺失或旧于 `frontend/src`（必要时执行 `npm ci && npm run build`）；桌面 Anki 在线且开启 `auto_provision` 时幂等初始化默认牌组与 `AnkiLoom_Basic`；启动单进程 FastAPI 服务并打印本机与局域网手机访问地址。

| 参数 | 类型 | 默认值 | 适用场景与说明 |
| :--- | :--- | :--- | :--- |
| `--config`, `-c` | `Path` | 自动发现 | 指定配置文件路径 |
| `--host` | `str` | `runtime.host` (`127.0.0.1`) | 监听地址；默认仅本机可访问，**仅局域网手机访问时传 `0.0.0.0`** |
| `--port`, `-p` | `int` | `runtime.port` (`8766`) | 监听端口；仅 8766 被占用时修改 |
| `--rebuild` | `bool` | `false` | 强制重新构建前端静态包 |
| `--no-build` | `bool` | `false` | 跳过前端构建检查直接启动（适合已有 `dist/` 的容器或纯后端调试） |

---

### 3. `doctor` — 一键环境与连通性体检

```bash
uv run ankiloom doctor [--json] [--config "config.local.yaml"]
```

并发检查 `uv` / `node` / `npm` / `ffmpeg` 可用性、配置文件校验与 `delivery_mode` 来源（`env` / `yaml` / `default`）、AnkiConnect 通道状态、TTS 缓存目录、各 LLM Provider 与所有已启用词典 SQLite 可读性。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--config`, `-c` | `Path` | 自动发现 | 指定配置文件路径 |
| `--json` | `bool` | `false` | 输出机器可读 JSON（便于自动化脚本或发给 AI 排错） |

---

### 4. `adapt` — 按词典 ID 重新生成 AI 适配提示词包

```bash
uv run ankiloom adapt "<dict_id>" [--lang en] [--role always] [--word "apple"] [--out "..."]
```

> **何时需要运行？** `setup` 首次挂载 `.mdx` 时**已自动生成** `./data/ai_brief_<dict_id>.txt`，无需立刻重复运行 `adapt`。仅当你对自动抽样词不满意（想通过 `--word` 指定特定词头）或为早期已挂载的旧词典重新生成提示词包时使用。

由 `dict_id` 从 `config.local.yaml` 自动反查 `raw_sqlite_path`、`lang` 与 `label`，自动跨步抽取 2 个精简代表词并完成保结构 DOM 瘦身，输出 `./data/ai_brief_<dict_id>.txt`。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `DICT_ID` | `str` | **必填** | YAML 中配置的词典 `id` |
| `--config`, `-c` | `Path` | 自动发现 | 配置文件路径 |
| `--lang`, `-l` | `str` | 自动反查 | 显式限定语种组（仅多语种重名 ID 时需要） |
| `--role` | `str` | 继承词典 `trigger_mode` | 提示词建议的调度角色：`always` \| `on_demand` \| `fallback` |
| `--word`, `-w` | `list[str]` | 自动抽样 | 指定样本词头（可重复多次传参） |
| `--max-chars` | `int` | `4500` | 单条瘦身 HTML 最大字符预算 |
| `--out`, `-o` | `Path` | `./data/ai_brief_<id>.txt` | 提示词文件输出路径 |

---

### 5. `check` — 确定性验收词典解析与 MDD 音频

```bash
uv run ankiloom check "<dict_id>" [WORD1 WORD2 ...] [--json] [--config "..."]
```

复用 `test-parse` 引擎验证 `selectors` 与 `field_transforms`，输出分层 `selector_hits`、抽取结果、诊断告警及 `mdd_exists` 音频存在性校验。**不传词头时自动跨步抽取 3 个代表词**。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `DICT_ID` | `str` | **必填** | YAML 中配置的词典 `id` |
| `HEADWORDS` | `list[str]` | 自动抽取 3 词 | 可选测试词头列表 |
| `--config`, `-c` | `Path` | 自动发现 | 配置文件路径 |
| `--lang`, `-l` | `str` | 自动反查 | 显式限定语种组 |
| `--json` | `bool` | `false` | 输出结构化 JSON 供 AI 迭代修复 |

---

### 6. `anki-schema` — 固化真实 Anki 笔记类型供云端/离线导出使用

```bash
# 最常用：使用 runtime.default_lang（默认 en），读取 config.local.yaml 对应 note_type 并写回 schema_file
uv run ankiloom anki-schema

# 固化其他语种映射（如 ja）
uv run ankiloom anki-schema --lang ja

# 显式指定 Anki 笔记类型（Note Type）导出；加 --no-save 可仅导出 JSON 不改写 YAML
uv run ankiloom anki-schema --lang en --model "MyVocabPro" [--no-save]
```

> **适用场景**：**仅当你使用自定义 Anki 笔记类型（非内置 `AnkiLoom_Basic`）且准备在无法直连本机 Anki 的云端/Docker 环境导出 `.apkg` 时运行**（本机桌面 `hybrid` 模式会自动缓存，无需手动运行）。

通过 AnkiConnect 拉取目标 **笔记类型（Note Type）** 的真实 `model_id`、完整有序字段、全部卡片模板与 CSS，原子写入 `./data/anki_schema/<slug>.json`，并默认以保注释双引号方式写回 `anki.mappings.<lang>.schema_file`。

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--lang`, `-l` | `str` | `runtime.default_lang` (`en`) | 目标语种映射：决定从哪个 `anki.mappings.<lang>` 读取 `note_type`，并把 `schema_file` 写回该分组（默认语种可省略） |
| `--model`, `-m` | `str` | `anki.mappings.<lang>.note_type` | 显式指定要导出的 Anki **笔记类型名（Note Type）**（在 Anki「工具 → 管理笔记模板」中查看；不是牌组名） |
| `--no-save` | `bool` | `false` | 仅导出 Schema JSON 文件，不写回 `config.local.yaml` |
| `--out`, `-o` | `Path` | `./data/anki_schema/<slug>.json` | 自定义导出 JSON 路径 |
| `--config`, `-c` | `Path` | `config.local.yaml` | 读取映射并回写 `schema_file` 的配置文件 |

---

## 二、高级底层命令（完整保留，适合精细控制与脚本编排）

| 命令 | 参数与用途 | 示例 |
| :--- | :--- | :--- |
| **`dict import-jsonl`** | `<path> --dict-id <id> [--lang] [--label] [--out] [--mount] [-c cfg] [--json]`<br>按 [标准 JSONL 契约](JSONL_SCHEMA.md) 逐行强校验入库（错行记录行号跳过），同步建立 `headword` 与 `aliases` 索引，可选 `--mount` 保注释挂载至 `config.local.yaml` | `uv run ankiloom dict import-jsonl "./en_core.jsonl" --dict-id "en_core" --mount` |
| **`inspect-dict`** | `<path> [--json]`<br>低内存毫秒级预检 `.mdx`/`.mdd`/`.sqlite` 的压缩、加密、分卷扩展名与 `ffmpeg` 需求；对 `.jsonl` 执行标准契约全量逐行校验 | `uv run ankiloom inspect-dict "./MyDicts/en/dict.mdx" --json` |
| **`index`** | `<source> --out <sqlite> [--mdd <file> ...] [--no-mdd]`<br>手动构建 Raw Layer SQLite 索引（`.mdx` 可精确指定 `.mdd` 分卷；`.jsonl` 按标准契约逐行校验并建 `aliases` 索引） | `uv run ankiloom index "./dict.mdx" --out "./data/dicts/en_main.sqlite" --mdd "./dict.1.mdd"` |
| **`dump-raw`** | `<sqlite> <headword> [--compact] [--max-chars 4500] [-o <file>]`<br>从 Raw SQLite 导出未受第三方 GUI 污染的原始 HTML | `uv run ankiloom dump-raw "./data/dicts/en_main.sqlite" "record" --compact` |
| **`ai-brief`** | `<sqlite> [--id] [--label] [--lang] [--role] [--word ...] [-o <file>]`<br>不依赖配置文件，直接对任意 SQLite 索引生成 AI 适配提示词包 | `uv run ankiloom ai-brief "./data/dicts/en_main.sqlite" --id en_main --lang en` |
| **`test-parse`** | `<dict_id> <word1> [word2 ...] [-c cfg] [--lang] [--json]`<br>显式指定词头运行解析与 MDD 校验 | `uv run ankiloom test-parse "en_main" "apple" "record" --json` |
| **`inspect-anki`** | `[-c cfg] [--model "<NoteType>"] [--export-schema <json>] [--json]`<br>只读查看本机 Anki 牌组、笔记类型、字段顺序与模板；支持仅导出 schema 而不改 YAML | `uv run ankiloom inspect-anki --model "MyVocab" --json` |
| **`serve`** | `[-c cfg] [--host] [--port]`<br>直接启动 FastAPI 服务（不做前端构建检查与 Anki 初始化，适合容器入口） | `uv run ankiloom serve --host 0.0.0.0 --port 8766` |
| **`init-anki`** | `[-c cfg]`<br>单独执行默认牌组与 `AnkiLoom_Basic` 的幂等初始化 | `uv run ankiloom init-anki` |

---

## 三、常见错误速查

| 现象 / 报错 | 原因与解决方法 |
| :--- | :--- |
| `Dictionary id 'xxx' not found` | 该 ID 未出现在 `config.local.yaml` 中，请先运行 `setup` 或检查 `dictionaries.<lang>.sources[].id` 拼写 |
| `E-ANKI-OFF: Unable to reach AnkiConnect` | 桌面 Anki 未启动、未安装 AnkiConnect（`2055492159`）或 macOS App Nap 挂起；启动/切回 Anki 窗口重试 |
| `Note Type 'xxx' not found in Anki` | 笔记类型名严格区分大小写；运行 `uv run ankiloom inspect-anki` 核对精确名称 |
| `Config validation error` | YAML 语法或字段类型不合法（含非法正则）；对照报错行号或字段路径修正 `config.local.yaml` |
