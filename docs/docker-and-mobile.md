# Docker 容器化部署与移动端随手制卡指南

AnkiLoom 提供单容器镜像（内置前端静态产物、Python 3.13、`uv` 与 `ffmpeg`），默认采用 **V1.6 智能 `hybrid` 模式**：

| 模式 | 配置方式 | 适用场景 | 行为说明 |
| :--- | :--- | :--- | :--- |
| **`hybrid`（默认推荐）** | YAML `delivery_mode: "hybrid"`（`.env` 留空即可） | 桌面 + 局域网手机，或偶尔离线 | 每 30 秒及切回窗口时探测 AnkiConnect：**在线自动直推 + Re-loom，离线自动切为导出 `.apkg` 且本地历史去重（免 503）** |
| **`apkg`** | `.env` 设 `ANKILOOM_DELIVERY_MODE=apkg` | VPS / NAS 云端独立部署，永不连桌面 Anki | 零 AnkiConnect 探测；主按钮导出 `.apkg` 供手机 Anki 导入；隐藏 Re-loom 与快照入口 |
| **`ankiconnect`** | YAML 或 `.env` 设 `ankiconnect` | 严格桌面直推 | 始终要求桌面 Anki 在线（离线进料 503 提醒开启 Anki） |

> **重要变更（V1.6）**：`docker-compose.yml` 不再强制默认注入 `ANKILOOM_DELIVERY_MODE=ankiconnect`，而是使用 `${ANKILOOM_DELIVERY_MODE:-}`——留空时自动以 `config.local.yaml`（默认 `hybrid`）为准；只有当你在 `.env` 或容器环境变量中显式设值时才会锁定模式（网页设置抽屉会以只读状态卡明确标注来源）。

---

## 一、桌面端 / 局域网 Docker 快速启动（默认智能 `hybrid`）

只需安装 Docker 与桌面端 Anki（安装 AnkiConnect 插件 `2055492159`）：

```bash
cp .env.example .env
cp config.template.yaml config.local.yaml
docker compose up -d --build
```

- 本机访问 `http://127.0.0.1:8766`，同局域网手机访问 `http://<电脑局域网IP>:8766`。
- 容器通过 `http://host.docker.internal:8765` 连接宿主机 AnkiConnect（macOS / Windows Docker Desktop 开箱即用；Linux 由 `extra_hosts` 映射）。
- **Linux 提示**：若宿主机 AnkiConnect 仅监听 `127.0.0.1`，可在 Anki 插件配置中将 `webBindAddress` 设为 `0.0.0.0`（确保防火墙不对外网开放 8765），或在 compose 中使用 `network_mode: host`。
- 手机通过局域网访问桌面容器时，只要宿主机 Anki 开着，手机上也能直接走「Hybrid · 直推」；关掉电脑 Anki 后 30 秒内或切回页面自动变为「Hybrid · APKG」。

---

## 二、云端 / NAS 容器部署（纯 `.apkg` 移动制卡）

### 1. 准备词典索引与自定义模板 Schema
先在本地用 `uv run ankiloom setup "./MyDicts"`（或无本地词典时 `uv run ankiloom setup --demo`）将词典索引建至 `./data/dicts/`，并在 `config.local.yaml` 中使用相对路径（如 `./data/dicts/en_learner.sqlite`）。

如果你使用自定义 Anki **笔记类型（Note Type）**（非内置 `AnkiLoom_Basic`），先在 `config.local.yaml` 中配置好 `anki.mappings.<lang>.note_type`，然后在桌面开着 Anki 执行一次：

```bash
# 默认读取 config.local.yaml 中 runtime.default_lang（通常为 en）对应的 note_type 并写回 schema_file
uv run ankiloom anki-schema
# 如还配置了日语等其他语种的自定义模板，按语种再执行一次：
uv run ankiloom anki-schema --lang ja
# 也可显式指定 Anki「工具 → 管理笔记模板」中的笔记类型名：
uv run ankiloom anki-schema --lang en --model "MyVocabPro"
```

该命令会把目标笔记类型的真实 `model_id`、完整有序字段、卡面模板与 CSS 固化到 `./data/anki_schema/<模板名>.json` 并自动写回 `anki.mappings.<lang>.schema_file`，确保云端导出的 `.apkg` 在目标牌组导入手机 Anki 时零克隆，且网页右栏 100% 还原自定义卡面。

### 2. 配置 `.env`（选择安全访问方式）

- **方式 A：公网 HTTPS 反代（Caddy / Nginx / Cloudflare Tunnel）** — 开启强口令门禁：
  ```dotenv
  ANKILOOM_DELIVERY_MODE=apkg
  ANKILOOM_API_TOKEN=replace-with-a-long-random-secret
  ENV_LLM_API_KEY=sk-...
  ```
  浏览器访问时弹出极简解锁界面，验证一次后下发 30 天 `HttpOnly` 签名 Cookie（兼容音频流 HTTP Range 206、沙箱逃生舱配套资源与 `.apkg` 下载）；快捷指令与脚本使用 `Authorization: Bearer <YOUR_TOKEN>` 或 `X-API-Key: <YOUR_TOKEN>`。

- **方式 B：Tailscale / WireGuard / 局域网内网** — 留空口令免密直连：
  ```dotenv
  ANKILOOM_DELIVERY_MODE=apkg
  ANKILOOM_API_TOKEN=
  ```

### 3. 启动容器
```bash
docker compose up -d --build
docker compose ps
```

---

## 三、移动端 PWA 与 `.apkg` 导入闭环

1. **添加到主屏幕（PWA）**：iOS Safari 点击分享 →「添加到主屏幕」；Android Chrome 菜单 →「安装应用」。
2. **单手审卡**：`< 1024px` 窄屏底部常驻拇指操作栏（`跳过` / `播音` / `确认并下一词`）。
3. **导出与导入 `.apkg`**：
   - 点击顶栏 **「导出 APKG (N)」**，打包所有已确认卡片及原声/TTS 音频，并自动归档队列；
   - **iOS (AnkiMobile)**：下载后点击 `.apkg` →「用 Anki 打开」；
   - **Android (AnkiDroid)**：直接点击 `.apkg` 选择 AnkiDroid 导入；
   - **防断网重下**：服务端留存最近 20 批导出包，可在顶栏 **「⋯ 更多 → APKG 导出历史」** 随时重新下载。

---

## 四、随手投递 API（`POST /api/intake/capture`）与 iOS 快捷指令

阅读外文文章时随时把生词投递入队并触发后台词典预热：

- **接口**：`POST https://<你的域名>/api/intake/capture`
- **鉴权**（仅开启 `ANKILOOM_API_TOKEN` 时需要）：`Authorization: Bearer <YOUR_TOKEN>` 或 `X-API-Key: <YOUR_TOKEN>`
- **JSON 示例**（也支持 `text/plain` 发送 `词头` 或 `词头<TAB>语境`）：
  ```json
  {
    "headword": "ephemeral",
    "lang": "en",
    "context_hint": "阅读遇到的语境或原句",
    "notes": "可选个人备注",
    "source_url": "https://example.com/article"
  }
  ```
  `lang` 可省略：含平/片假名时自动归入 `ja`，其余归入 `runtime.default_lang`。

### iOS 快捷指令 30 秒配置
1. 新建快捷指令，开启 **「在共享表单中显示」**（勾选「文本」）。
2. 添加 **「获取 URL 内容」**：URL 填 `https://<你的域名>/api/intake/capture`，方法选 `POST`，标头加 `Content-Type: application/json`（开启门禁时加 `Authorization: Bearer <口令>`），JSON 请求体设置 `headword` = 「快捷指令输入」。
3. 添加 **「获取词典值」** 取 `message`，接 **「显示通知」**。

> 提示：可在网页右上角 **设置抽屉 → 输出模式与随手投递 API** 一键复制当前实例的 `curl` 与 JSON 模板。
