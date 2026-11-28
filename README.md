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

> 环境要求：**Python 3.13+ & [`uv`](https://docs.astral.sh/uv/getting-started/installation/)**、**Node.js 20+**（首次自动构建前端），桌面直推需 Anki 安装 **AnkiConnect** 插件（代码 `2055492159`）。完整手把手教程见 **[零基础上手指南](docs/getting-started.md)**。

```bash
# 1. 安装依赖（自动创建隔离的 .venv）
uv sync

# 2. 一键初始化配置、扫描并建词典索引（没有本地词典可跳过此步，开箱即可用）
uv run ankiloom setup "./MyDicts"

# 3. 启动工作台（自动构建前端、Anki 在线时自动初始化默认牌组与模板）
uv run ankiloom start
```

浏览器打开 **`http://127.0.0.1:8766`** 即可开始制卡。默认 `hybrid` 智能模式会每 30 秒及切回窗口时自动探测桌面 Anki：**Anki 开着自动直推，关掉自动切为导出 `.apkg`**，零手动切换。

---

## 三种使用场景

| 场景 | 推荐配置 | 体验亮点 |
| :--- | :--- | :--- |
| **桌面主力（本机 Anki）** | 默认 `hybrid`（或 `ankiconnect`） | Anki 在线时实时 SSOT 去重、一键直推、橙旗（`flag:2`）旧卡返工（Re-loom，绝不覆盖手写笔记）、只读 `.xlsx` 快照备份 |
| **云端 / 手机随手制卡** | `apkg`（Docker 部署） | 手机 PWA 单手审卡 + 底部拇指栏、iOS 快捷指令直连 `/api/intake/capture` 随手投递、打包标准 `.apkg`（含原声/TTS）导入 AnkiMobile / AnkiDroid |
| **桌面 + 手机两者兼用（默认）** | **`hybrid`（智能自适应）** | 桌面开 Anki 自动显示 **「Hybrid · 直推」**，关掉 Anki 或云端离线自动切为 **「Hybrid · APKG」**，自定义模板自动缓存真实 `model_id` 杜绝导入克隆模板 |

---

## 常用 CLI 命令（6 个记住就够用）

所有命令均通过 `uv run ankiloom <command>` 执行；高级底层命令与参数详情见 **[CLI 完整命令参考](docs/cli.md)**。

| 命令 | 一句话用途 |
| :--- | :--- |
| `uv run ankiloom setup "<词典目录>" [--lang en]` | 一条命令初始化 `config.local.yaml`、扫描建索引、挂载词典并生成 AI 适配提示词包（重复运行幂等秒跳） |
| `uv run ankiloom start [--host 0.0.0.0] [--port 8766]` | 自动构建前端、初始化 Anki 并启动工作台，同时打印本机与局域网手机访问地址 |
| `uv run ankiloom doctor [--json]` | 一键体检 `uv` / `node` / `ffmpeg` / 配置校验 / 词典索引 / AnkiConnect / LLM / TTS |
| `uv run ankiloom adapt "<dict_id>"` | 按词典 ID 生成精简 AI 适配提示词包（交给任意网页 AI 即可写出 CSS 选择器） |
| `uv run ankiloom check "<dict_id>" [词...]` | 确定性验收选择器与 MDD 音频命中（不传词时自动跨步抽取代表词） |
| `uv run ankiloom anki-schema [--lang en]` | 固化本机真实 Anki 模板 Schema 至 `./data/anki_schema/` 并写回配置，供云端 `.apkg` 零克隆导入 |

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
| **[零基础上手指南](docs/getting-started.md)** | 安装依赖、整理词典目录、`setup` → `start` → 第一次制卡 → `adapt`/`check` 适配词典 → `anki-schema` 接入自定义模板 |
| **[CLI 完整命令参考](docs/cli.md)** | 6 个常用命令 + 8 个高级命令的参数表、用法示例与常见错误排查 |
| **[完整配置参数手册](docs/configuration.md)** | `storage` / `runtime` / `auth` / `llm` / `tts` / `dictionaries` / `anki` 全部配置项、模式来源优先级与热重载机制 |
| **[词典适配与 AI 协作指南](docs/dictionary-adaptation.md)** | 格式/音频兼容性、`L2_CSS` 选择器与 `field_transforms` 契约、网页 AI 与 Coding Agent 自动闭环流程 |
| **[自定义 Anki 模板接入指南](docs/anki-template-guide.md)** | 局部接管已有复杂模板、防覆盖白名单、自动模板对齐与云端 `anki-schema` 固化 |
| **[Docker 容器与移动端随手制卡](docs/docker-and-mobile.md)** | 智能 `hybrid` / `apkg` 容器部署、安全门禁、PWA 主屏安装与 iOS 快捷指令接入 |
| **[系统设计规范](doc/SPEC_v1.md)** · **[变更日志](CHANGELOG.md)** | V1.6 架构契约、状态机、异常矩阵与版本演进记录 |

---

## 版权与开源协议

- 本仓库**不包含、也不分发任何第三方商业词典数据、音频资产或个人词表**；所有测试与演示截图均由代码合成夹具生成。请合法使用个人拥有授权的词典资源。
- 本项目基于 [MIT License](LICENSE) 开源。
