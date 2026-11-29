# AI Agent 全自动配置与验收手册（Agent Setup Playbook）

> **给人类用户的使用方式**：
> 如果你在本仓库目录中使用 **Claude Code / Cursor / Antigravity / Windsurf / Codex** 等 AI Coding Agent，不需要自己手改任何 YAML，直接向 Agent 发送下面这句话即可：
>
> ```text
> 请完整阅读并严格按照 docs/agent-setup-playbook.md 的流程，访谈我的需求，帮我把 AnkiLoom 配置、词典适配、Anki 模板映射与验收全部做到开箱可用。
> ```
>
> **以下内容为写给 AI Agent 的标准作业程序（SOP），请 Agent 严格按阶段执行。**

---

## 0. Agent 执行铁律（不可违背）

在执行任何操作前，你必须遵守以下硬约束：

1. **只配置，不改业务代码**：禁止修改 `src/` 与 `frontend/src/` 的任何业务源码；所有词典差异与 Anki 模板差异一律通过 `config.local.yaml` 与 `.env` 完成。
2. **禁止覆盖模板与泄露私密文件**：写目标严格锁定 `config.local.yaml` 与 `.env`；**严禁**修改 `config.template.yaml`、`.env.example`，**严禁**执行 `git add` / `git commit` / `git push` 或将用户的词典/密钥写入仓库受追踪文件。
3. **强制使用 `uv run`**：所有 Python / CLI 操作统一通过 `uv run ...` 执行，禁止使用系统裸 `python` 或 `pip`。凡路径、笔记类型名或词头含空格、中文/日文、括号，必须使用英文双引号 `"..."` 包裹。
4. **YAML 统一双引号与禁止空映射**：
   - 所有自动或手动写入 `config.local.yaml` 的字符串值（尤其 `"off"`、路径、正则、Jinja2 模板）必须使用英文双引号 `"..."`。
   - **严禁**在 `anki.mappings.<lang>.fields` 中写入空字符串映射（如 `Level: ""`）；用户私有或留空字段必须直接从 `fields` 与 `reloom_updatable_fields` 中完全省略。
5. **严禁凭记忆猜词典类名**：编写 `L2_CSS` 选择器只能基于 `ankiloom setup` / `adapt` / `dump-raw --compact` 从 Raw SQLite 导出的纯净原始 HTML，绝不凭记忆猜测商业词典 DOM。
6. **密钥只入 `.env`**：云端 LLM API Key、安全门禁口令等密钥仅写入 `.env`，`config.local.yaml` 中只引用 `"${ENV_LLM_API_KEY}"` / `"${ANKILOOM_API_TOKEN:-}"`。
7. **以用户确认驱动决策**：在覆盖已有配置、接入用户自定义 Anki 模板字段或决定返工白名单前，必须向用户确认清楚，不得擅自猜测用户的私有字段。

---

## Phase 0：静默环境侦察（先查后问）

在向用户提问之前，先静默运行以下只读命令掌握本机现状（不要修改任何文件）：

```bash
uv --version
node -v
ffmpeg -version 2>/dev/null | head -n 1 || echo "ffmpeg: missing"
ls -la config.local.yaml .env frontend/dist/index.html 2>/dev/null || true
uv run ankiloom doctor --json || true
```

记录以下事实供 Phase 1 针对性提问：
- `uv` / `node` / `ffmpeg` 是否安装（若缺 `uv` 或 `node`，先告知用户安装命令再继续）；
- 是否已存在 `config.local.yaml` 与 `.env`；
- 桌面 AnkiConnect 是否在线（若在线，后续可直接探测牌组与笔记类型）；
- 现有已挂载词典及当前 `delivery_mode`。

---

## Phase 1：交互式需求访谈（分步向用户收集所需信息）

向用户简洁汇报 Phase 0 侦察结果，并一次清晰询问以下 4 组关键需求（尽量给选项，降低用户输入成本）：

### Q1. 使用场景与输出模式
请用户选择：
- **A. 桌面 + 局域网手机兼用（默认推荐）**：`anki.delivery_mode: "hybrid"`（桌面开 Anki 自动直推，关掉 Anki 自动切 `.apkg` 导出）
- **B. 严格本机桌面直推**：`anki.delivery_mode: "ankiconnect"`
- **C. 云端 / NAS / Docker 纯移动制卡**：`.env` 设置 `ANKILOOM_DELIVERY_MODE=apkg`（顺便确认是否需要设置 `ANKILOOM_API_TOKEN` 公网门禁口令）

### Q2. 词典来源与目标语种
请用户提供：
- **有本地词典（`.mdx`/`.mdd` 或符合 `docs/JSONL_SCHEMA.md` 的标准 `.jsonl`）**：询问词典目录路径，以及目录是否已按 `en/`、`ja/` 分语种子目录（若未分级，询问该批词典归属语种）。如有多本词典，顺带询问每本词典期望的角色（主力 `always` / 补漏 `fallback` / 专项发音或词源按需 `on_demand`）及偏好优先级。
- **暂无本地词典，想先快速体验**：建议启用内置无版权英/日示例词典（`uv run ankiloom setup --demo`）。
- **提示用户语种边界**：架构支持任意语种，但目前中文界面且仅对英语（`en`）与日语（`ja`）充分实测。

### Q3. Anki 目标牌组与模板策略
请用户选择：
- **方案 1：先用内置 `AnkiLoom_Basic` 快速体验**
  - 提醒用户：`uv run ankiloom start` 在桌面 Anki 在线且 `auto_provision: true` 时会自动创建 `AnkiLoom::EN`/`JA` 牌组和 `AnkiLoom_Basic` 笔记类型；若想保持主力 Anki 绝对干净，建议先在桌面 Anki 通过 **「文件 → 切换配置表（Switch Profile）」** 切出一个测试档案。
- **方案 2：接入用户自己已有的 Anki 模板（笔记类型 / Note Type）**
  - 请用户确保桌面 Anki 已打开并安装了 AnkiConnect（`2055492159`），然后你立即执行：
    ```bash
    uv run ankiloom inspect-anki --json
    ```
  - 把查到的 `decks` 与 `models`（笔记类型列表）展示给用户，请用户指定目标牌组和笔记类型名；
  - 接着执行：
    ```bash
    uv run ankiloom inspect-anki --model "<用户选定的笔记类型名>" --json
    ```
  - 把该笔记类型的**完整有序字段列表**列出，引导用户按 **四类字段边界** 确认每个字段的归属（参考 [docs/anki-template-guide.md](anki-template-guide.md)）：
    1. **① 自动装配 & 允许橙旗返工更新**（音标 / 单词音 / 词性 / 释义 / 例句 / 译文 / 例句音分别映射到哪个字段？例句与译文是否合并为 `<br>`？）
    2. **② 仅初次建卡写入、返工严禁覆盖**（如词头字段、UID 首字段、表格透传列）
    3. **③ 希望在审卡中栏手写编辑的自维护字段**（如笔记、词源，以及是否允许返工更新）
    4. **④ 完全私有 / 留空字段**（确认由 AnkiLoom 完全忽略，不写入 `fields` 与 `reloom_updatable_fields`）
  - 顺便确认去重策略：`strict`（严防重复，默认）或 `warn`（允许一词多卡并提示已有张数）。

### Q4. 可选 AI 造句与 TTS 语音偏好
- 是否需要启用审卡按 `G` 键的 AI 现编例句（或 `L3_LLM` 词典解析）？若需要，询问使用本地 Ollama 模型名还是云端 OpenAI 兼容 API（`base_url`、`model`、`API Key` —— 仅写入 `.env`）。
- Edge-TTS 默认开箱可用（英语 `en-GB-SoniaNeural`，日语 `ja-JP-NanamiNeural`），询问是否需要更换音色。

---

## Phase 2：词典建库与 `L2_CSS` 确定性闭环适配

获得用户回复后，按如下流程执行：

### 2.1 初始化依赖与词典索引
```bash
# 确保项目虚拟环境就绪
uv sync

# 方式 A：挂载本地词典目录（已按 en/、ja/ 分级则不加 --lang；未分级则加 --lang <lang>）
uv run ankiloom setup "<用户词典目录>"

# 方式 B：用户选择先用内置示例词典体验
uv run ankiloom setup --demo
```
- 检查 `setup` 输出，记录新挂载的每个 `dict_id`、对应的 `lang`、`tier` 以及自动生成的 `./data/ai_brief_<dict_id>.txt`。
- 若检测到 `.spx` / `.aac` 音频且本机缺少 `ffmpeg`，提醒用户安装 `ffmpeg`（如 `brew install ffmpeg`）以获得最佳原声支持。

### 2.2 逐本适配 `.mdx`（`L2_CSS`）选择器并验收
对每本 `tier: "L2_CSS"` 且 `selectors` 为空的词典：
1. **直接读取** `setup` 自动生成的 `./data/ai_brief_<dict_id>.txt`（不要重复跑 `adapt`，除非样本词不够典型需要用 `uv run ankiloom adapt "<dict_id>" --word "<词>"` 重抽样）。
2. 严格依据 [docs/dictionary-adaptation.md](dictionary-adaptation.md) 与提示词中的 11 个受支持 `selectors` 键（`entry_head`、`ipa`、`word_audio`、`sense_block`、`pos`、`definition`、`definition_translation`、`example_block`、`example_text`、`example_translation`、`example_audio`）和 5 个 `field_transforms` 原语编写配置。
   - **除纯发音词典外，释义型词典必须填写 `pos` 选择器**。
   - `selectors` 与 `field_transforms` 写在对应 `- id: "<dict_id>"` 条目内；
   - `field_priority` 写在与 `sources:` **同级**的 `dictionaries.<lang>.field_priority` 下（按用户偏好排序）；
   - 按用户期望设置 `trigger_mode`（主力 `"always"` / 补漏 `"fallback"` / 专项 `"on_demand"`）或细粒度 `module_modes`。
3. 运行确定性验收命令：
   ```bash
   uv run ankiloom check "<dict_id>" --json
   ```
4. **判绿标准（必须全部满足，不满足则结合 `dump-raw --compact` 迭代修正直至全绿）**：
   - 全部样本词 `found == true`；
   - `config_warnings == []`、`diagnostics == []`；
   - `selector_summary` 中无非预期的 `never_matched`；
   - `pronunciations` / `definition_items`（含 `pos`）/ `examples` 抽取干净无串位，且不出现词头混入音标；
   - 含 `.mdd` 音频的词典，样本中带音频条目的 `mdd_exists == true`。

---

## Phase 3：配置自定义 Anki 模板、LLM/TTS 与云端 Schema

1. **写入 `anki.mappings.<lang>`**（仅当用户选择接入自定义模板或修改默认牌组时）：
   - 设置 `anki.auto_provision: false`；
   - 确保 `deck`、`note_type`、`dedup_field`、`headword_field`（若首字段为 UID 则必填）、`dedup_mode`、`tags`（保留 `lang::<lang>`）、`fields`、`reloom_updatable_fields`、`editable_extra_fields` 与 Phase 1 用户确认的方案 100% 一致；
   - 所有字符串值使用双引号；**再次核对私有字段未出现在 `fields`（无 `字段名: ""`）与 `reloom_updatable_fields` 中**。
2. **写入 `.env` 与 LLM / TTS 配置**（如用户提供）：
   - 云端密钥、公网门禁口令与 Docker `ANKILOOM_DELIVERY_MODE` 写入 `.env`；
   - `config.local.yaml` 中仅配置 provider 的 `base_url`、`model`、`task_routing` 与 `"${ENV_LLM_API_KEY}"` 占位符。
3. **云端 / Docker 模板固化**（若用户使用自定义模板且计划离线/云端导出 `.apkg`）：
   ```bash
   uv run ankiloom anki-schema --lang <lang>
   ```
   确认生成 `./data/anki_schema/<模板名>.json` 且已自动写回 `schema_file`。

---

## Phase 4：全链路终验与交付汇报

### 4.1 终验命令
```bash
# 1. 全链路健康与配置 Schema / 映射体检
uv run ankiloom doctor --json

# 2. 如前端静态包尚未构建，提前构建好让用户打开即用
test -f frontend/dist/index.html || (cd frontend && npm ci && npm run build)
```
检查 `doctor --json` 输出：
- `config.status == "ok"`；
- `mapping_warnings == []`（确认无空映射与白名单误配）；
- 所有已启用词典 `status == "ok"`；
- `tts.status == "ok"`；
- 若用户配置了 LLM，核查目标 provider `status == "ok"`（若本地 Ollama 未启动则如实提示用户）。

### 4.2 向用户输出一页交付清单
配置全部验收通过后，向用户汇报一份简洁清晰的交付卡片：
1. **已配置词典与验收状态**：每本词典的 `id` / 语种 / 角色（`always`/`on_demand`/`fallback`）/ `check` 验收结果与多词典 `field_priority` 顺序。
2. **Anki 输出与防覆盖摘要**：当前 `delivery_mode`、目标 `deck` 与 `note_type`、接管字段列表、返工白名单列表，以及**明确确认未被触碰的私有字段清单**。
3. **一键启动方式**：
   - 本机启动：`uv run ankiloom start`，浏览器访问 `http://127.0.0.1:8766`；
   - 局域网手机访问：`uv run ankiloom start --host 0.0.0.0`；
   - Docker 部署：`docker compose up -d --build`（如选方案 C）。
4. **首批推荐试查词与安全验收建议**：
   - 提供 2–3 个刚通过 `check` 的代表词（若启用了 `--demo`，可直接在网页「+ 导入」弹窗点击内置示例词一键填入）；
   - 提醒用户先按 **`P`** 核对右栏「Anki 实景预览」，推送 1 张测试卡确认无误后再批量制卡；若想测试返工，可在 Anki 给测试卡打橙旗（`flag:2`）并在工作台点击「更多 → 拉取返工旗标」验证私有字段完好无损。
