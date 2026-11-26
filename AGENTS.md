# AnkiLoom 仓库开发与协作规范（AGENTS.md）

本文件对所有在本仓库工作的编码 Agent 长期生效。动手修改代码前，必须严格遵守以下红线。

## 1. 架构硬红线（不可违背）

* **唯一真理源（SSOT）**：Anki 是卡片数据的唯一真理源。**严禁**编写任何回写用户 Excel 文件的代码，**严禁**引入 OneDrive 文件锁检测或双向 Diff 同步逻辑。
* **极简界面约束**：前端必须为单一视图（无路由、无列表页、无统计页、无配置表单页），构建为纯静态文件由 FastAPI 托管。
* **轻量运行时**：并发与后台预热仅允许使用 Python 原生 `asyncio`，**严禁**引入 Redis、Celery、PostgreSQL 等外部重型服务。
* **核心与私有解耦**：所有词典路径、Anki 模板映射与字段名必须通过 YAML 配置驱动，严禁在核心业务逻辑中硬编码具体词典名或单一语种字段。
* **防覆盖铁律**：Re-loom（旧卡返工）模式推送 `updateNoteFields` 时，必须严格按 `reloom_updatable_fields` 白名单过滤字段，绝对禁止覆盖未授权字段（如用户的 `Notes`）。

## 2. 开发工作流与测试纪律

* **先计划后编码**：每个阶段动工前，先列出本阶段改动文件清单与验收命令，等待人类确认后再写代码。
* **里程碑闭环**：每完成一个里程碑，必须运行 `pytest` 及前端构建校验，确保全部通过后方可向人类汇报并进入下一阶段。
* **词典测试夹具纪律**：
  * 自动化测试严禁依赖任何外部版权 `.mdx`/`.mdd` 文件。
  * 必须通过脚本在 `tests/` 中动态合成微型 `.mdx`/`.mdd` 测试夹具，确保仓库 100% 开源合规且 CI 可独立复现。
  * 编写特定词典的 `L2_CSS` 配置时，只采信从本工具 SQLite 索引导出的纯净原始 HTML，绝不采信第三方词典 GUI 软件渲染污染后的 HTML。
* **SQLite 并发纪律**：所有数据库连接初始化必须启用 `WAL` 模式与 `busy_timeout = 5000`。

## 3. Python 环境隔离铁律（严禁违反）
- **严禁污染全局环境**：禁止在任何情况下执行裸 `pip install`、`python`、`pytest`，严禁读写系统 Python 或 conda `base` 环境。
- **强制使用 `uv` 管理项目沙箱**：
  - 锁定项目 Python 版本（3.12+），所有依赖必须通过 `uv add` / `uv add --dev` 写入 `pyproject.toml` 与 `uv.lock`。
  - 所有命令、脚本、本地服务与测试必须统一通过 `uv run <command>` 执行（例如 `uv run pytest`、`uv run uvicorn ...`），确保在无状态子 Shell 中始终隔离于项目本地 `.venv/`。
- **启动前预检**：执行任何 Python 相关操作前，先运行 `uv --version` 检查可用性；若未安装，立即中止并提示用户安装，禁止擅自降级使用全局 `pip`。

## 4. 零配置约定与自动化测试纪律
- **默认契约优先**：
  - 输入端默认约定 3 列结构（`headword`、`lang`、`context_hint`）及纯文本行粘贴，不强制要求用户提供外部模板映射或样本文件。
  - 输出端必须内置 AnkiConnect 自动初始化逻辑（`createDeck` / `createModel`），检测到缺失时自动创建默认牌组与 `AnkiLoom_Basic` 笔记类型；若已存在则幂等跳过，绝不覆盖用户手动微调过的模板样式。
- **无版权测试夹具规范**：
  - 严禁向仓库提交任何真实商业 `.mdx`/`.mdd` 文件、个人词表或音频资产。
  - 里程碑 1 的自动化测试必须在 `pytest` fixture 中通过代码动态合成微型 `.mdx`/`.mdd`（至少覆盖普通词条、`@@@LINK=` 循环/多跳测试、二进制音频流读取）及测试 `.xlsx`，保证脱离外部文件即可在任意机器一键跑通全部测试。
- **真实词典适配纪律**：编写真实词典的 `L2_CSS` 选择器时，必须从本地已建好的 SQLite Raw 表导出纯净原始 HTML 样本，禁止基于第三方词典软件渲染后的 HTML 编写解析规则。

## 5. Git 版本控制与安全边界
- 每次提交前必须执行 `git status` 检查，严禁盲目使用 `git add .` 导致 `config.local.yaml`、`.env`、`*.mdx`、`*.mdd`、`*.db`、`*.sqlite` 或 `data/` 误入版本库。
- 按里程碑粒度执行符合 Conventional Commits 规范的本地提交，前提是当前里程碑对应 `uv run pytest` 全量通过。
- 仅允许本地分支操作与本地提交，**禁止自动执行 `git push` 或任何破坏性历史重写命令**。

## 6. V1 实战避坑与实现细节守则
- **MDict 纯 Python 流式读取铁律**：Python 3.13 下传统 `readmdict` / `mdict-utils` 存在 `python-lzo` 编译与 `distutils` 移除风险，必须继续维护内置纯 Python 流式解析器（`mdict_reader.py`）；严禁将 `.mdx`/`.mdd` 整文件 `read_bytes()` 载入内存，必须保持文件句柄分块读取以应对 GB 级真实 `.mdd`。
- **AnkiConnect 摘旗字段名与测试隔离**：调用 `setSpecificValueOfCard` 清除旗标时，`keys` 必须为复数 `["flags"]`（非 `"flag"`）、须带 `warning_check=True`，并按 `current_flags & ~0x7` 仅清除低 3 位；涉及 FastAPI / 进料去重的自动化测试必须显式注入 Mock/Offline `AnkiConnectClient`，避免命中本机已开启的真实桌面 Anki（`:8765`）。
- **L2_CSS 文本提取与同形词头配对**：解析词典 HTML 文本必须使用 `get_text("", strip=False)` 再替换 `\xa0` 并折叠空白，禁止使用 `get_text(" ")` 以免把行内音标标签（如 `ˈæp<i>ə</i>l`）拆碎；多同形词头词典应使用可选 `entry_head` 选择器分块配对音标与英/美音频，Raw SQLite 查词需保持 `ORDER BY (key = ?) DESC, id ASC` 使大小写精确匹配优先。
- **`ffmpeg` 运行时动态检测与降级**：严禁假设宿主机已安装 `ffmpeg`；处理 `.mdd` 魔数识别出的 `.spx`（Ogg/Speex）音频时必须通过 `shutil.which("ffmpeg")` 运行时检测，缺失或转码失败统一走 `E-MDD-MISS` 降级 TTS，且单元测试须同时覆盖有/无 `ffmpeg` 双路径。
- **前端单屏静态构建与只读进料**：读取 `.xlsx` 必须先读入内存 `BytesIO` 再只读打开（保障源文件 `mtime` 与字节零变更）；每次修改 `frontend/src/` 后必须运行 `cd frontend && npm run build` 刷新 `frontend/dist/` 才能在 FastAPI 单端口服务生效，且严禁在前端引入任何路由库。
- **`.env` 自动加载与思考模型 JSON 清洗**：`config.py` 必须加载配置文件同级及工作目录 `.env`（且真实 `os.environ` 优先级更高、不污染全局环境变量），避免 `${ENV_VAR}` 静默解析为空导致云端 API 无鉴权请求；LLM 客户端输出清洗（`_strip_json_fences`）必须剥离 `<think>`/`<thinking>`/`<reasoning>`/`<thought>`/`<analysis>` 标签（含孤立闭合标签）、BOM/零宽字符、Markdown 围栏与外层尾随逗号，且提取 JSON 时须优先外层对象起点（防止跳过含尾随逗号的外层对象而误提取内层子对象）；后端 LLM 路由须捕获 `LLMRequestError`/`LLMFormatError` 返回结构化 JSON，前端 `requestJson` 须对非 JSON 错误体做安全兜底，杜绝裸 500 文本引发 `Unexpected token 'I'`。
- **纯文本进料 Tab 键拦截与软空格容错**：HTML `<textarea>` 默认按 `Tab` 会转移焦点，前端进料框必须显式拦截 `Tab` 键在光标处插入 `\t` 并支持从 HTML 表格粘贴还原 `\t`；后端 `parse_quick_paste` 须兼容 `\t` 与 2 个及以上连续空格/NBSP/全角空格分隔，但严禁按单空格切分以免拆坏英文多词短语（如 `break down`）。
- **默认 3 列 `context_hint` 到 `Notes` 的模板映射**：`importer.py` 将 `context_hint` 作为核心列存入 `CardProposal.context_hint` 而非 `raw_row`，因此默认 Anki 映射模板必须使用 `{{ raw_row.notes or proposal.context_hint or '' }}`（仅写 `raw_row.notes` 会导致默认 3 列 Excel 推送时 `Notes` 恒为空），且 `Notes` 仍须严格排除在 `reloom_updatable_fields` 之外。
- **SSOT 进料去重与离线历史缓存边界**：`AnkiSyncService.find_existing_headwords` 禁止静默吞掉 `AnkiOfflineError` 返回空集（否则上层无法区分“在线未命中”与“Anki 离线”）；Anki 在线时去重必须严格以「本地活跃队列（`PENDING`/`ENRICHED`/`APPROVED`）∪ Anki 实时 `findNotes`」为准，确保在 Anki 删除卡片后可立即重导，同时**不得清空**本地 `synced_headwords` 历史表；Anki 离线时默认返回 `503 E-ANKI-OFF` 提醒用户开启 Anki，仅在用户明知风险显式确认（`allow_offline_fallback=true`）后，才启用完整本地历史（含 `synced_headwords` 与 `SYNCED`）强行拦重。
