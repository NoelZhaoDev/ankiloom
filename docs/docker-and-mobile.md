# Docker 容器化部署与移动端随手制卡指南

AnkiLoom 原生提供单容器镜像（内置前端静态构建产物、Python 3.13、`uv` 与 `ffmpeg`），并支持两种互补的工作流模式：

| 模式 | `ANKILOOM_DELIVERY_MODE` | 适用场景 | 卡片流转方式 | Re-loom 旧卡返工 |
| :--- | :--- | :--- | :--- | :--- |
| **桌面直推模式** | `ankiconnect`（默认） | 个人电脑本机运行，配合桌面端 Anki | 经 AnkiConnect 实时查重并直接 `addNote` | 支持 |
| **云端 / 移动端模式** | `apkg` | VPS / NAS 云端托管，手机浏览器或 PWA 随手审卡 | 打包标准 `.apkg`（含音频）下载后直接用手机 Anki 导入 | 明确禁用（防覆写旧卡） |
| **混合模式** | `hybrid` | 桌面主力直推，偶尔离线或给手机导出 `.apkg` | 同时支持直推与 `.apkg` 导出（导出自动跳过返工卡） | 支持（仅直推） |

---

## 一、桌面端 Docker 快速启动（沿用 AnkiConnect 流程）

无需本机安装 Python、Node.js 或 `ffmpeg`，只需 Docker 与桌面端 Anki（已安装 AnkiConnect 插件 `2055492159`）：

```bash
cp .env.example .env
cp config.template.yaml config.local.yaml
docker compose up -d --build
```

- 浏览器打开 `http://127.0.0.1:8766`。
- 容器内默认通过 `http://host.docker.internal:8765` 连接宿主机 AnkiConnect（macOS / Windows Docker Desktop 开箱即用；Linux 由 `docker-compose.yml` 中的 `extra_hosts` 映射）。
- **Linux 提示**：若桌面 AnkiConnect 仅监听 `127.0.0.1`，请在 Anki 插件配置中将 `webBindAddress` 设为 `0.0.0.0`（注意宿主机防火墙不要对外暴露 8765 端口），或在 `docker-compose.yml` 中改为 `network_mode: host`。

---

## 二、云端 / NAS 容器部署（移动端随手制卡）

### 1. 准备词典索引与配置文件

先在本地（或容器内）通过 `ankiloom index` 将你的个人词典转为只读 `.sqlite` 放入 `./data/dicts/`，并在 `config.local.yaml` 中使用相对路径（如 `./data/dicts/my_dict.sqlite`）挂载，确保容器内外路径一致。

### 2. 配置 `.env`（选择安全访问方式）

AnkiLoom 提供两种云端访问方案，二选一即可：

- **方式 A：公网 HTTPS 域名访问（推荐配合 Caddy / Nginx / Cloudflare Tunnel 反代）**
  在 `.env` 中设置强口令，开启单用户安全门禁：
  ```dotenv
  ANKILOOM_DELIVERY_MODE=apkg
  ANKILOOM_API_TOKEN=replace-with-a-long-random-secret
  ENV_LLM_API_KEY=sk-...
  ```
  - 浏览器访问时会自动弹出极简解锁界面，验证一次后下发 `HttpOnly` 签名 Cookie（默认有效 30 天），支持音频流、SSE 与 `.apkg` 下载。
  - 外部快捷指令与脚本通过在请求头携带 `Authorization: Bearer <YOUR_TOKEN>`（或 `X-API-Key: <YOUR_TOKEN>`）鉴权。
- **方式 B：Tailscale / WireGuard / 局域网内网访问**
  将 `ANKILOOM_API_TOKEN` 留空即可免密直连：
  ```dotenv
  ANKILOOM_DELIVERY_MODE=apkg
  ANKILOOM_API_TOKEN=
  ```

### 3. 启动容器

```bash
docker compose up -d --build
```

查看健康状态：`docker compose ps`（内置 `/api/health` 健康检查）。

---

## 三、移动端 PWA 安装与 `.apkg` 导入闭环

1. **添加到主屏幕（PWA）**：
   - **iOS Safari**：打开你的 AnkiLoom 网址 → 点击底部分享按钮 → **「添加到主屏幕」**，获得无地址栏干扰的全屏单手审卡体验。
   - **Android Chrome**：菜单 → **「添加到主屏幕 / 安装应用」**。
2. **单手审卡**：手机窄屏（`< 1024px`）底部常驻拇指操作栏（`跳过` / `播音` / `确认并下一词`），点选例句即自动播放原声或 TTS。
3. **打包导出 `.apkg` 并导入手机 Anki**：
   - 点击顶栏 **「导出 APKG (N)」**，系统将所有已确认卡片与对应音频（MDD 原声 / TTS MP3）打包为 `.apkg`，并自动归档队列（避免重复制卡）。
   - **iOS (AnkiMobile)**：Safari 下载 `.apkg` 后点击文件 → 选 **「用 Anki 打开」**，卡片与音频即自动并入 `AnkiLoom_Basic`（固定 `model_id`，多次导入绝不产生重复模板）。
   - **Android (AnkiDroid)**：下载后直接点击 `.apkg` 文件选择 AnkiDroid 导入。
   - **防下载中断兜底**：服务端自动保留最近 20 次导出批次，万一手机网络中断，可随时点击顶栏 **「⋯ 更多 → APKG 导出历史」** 重新下载。

### 自定义 Anki 模板（非 `AnkiLoom_Basic`）导出 `.apkg` 零克隆指南

如果你在 Anki 里使用的是自己的自定义笔记类型（例如 `eng`），**不要留空模板定义**，只需在桌面端开启 Anki 后执行一次导出：

```bash
uv run ankiloom inspect-anki --model "你的模板名" --export-schema "./data/anki_schema_en.json"
```

然后将生成的 JSON 文件放入 `./data/` 挂载目录，并在 `config.local.yaml` 对应语种的 `anki.mappings.<lang>` 下添加一行：

```yaml
schema_file: "./data/anki_schema_en.json"
```

这样导出的 `.apkg` 会携带与你桌面/手机 Anki **完全一致的 `model_id`、全部有序字段、卡面模板与 CSS**，导入手机 Anki 时会自动无缝并入原模板，且云端网页右栏「Anki 实景预览」也会 100% 还原你的自定义卡面。

---

## 四、随手投递 API（`POST /api/intake/capture`）与 iOS 快捷指令

无需打开网页，阅读英文/日文文章时随时把生词推送进 AnkiLoom 队列并立即触发后台词典预热。

### API 契约

- **地址**：`POST https://<你的域名>/api/intake/capture`
- **鉴权**（仅开启 `ANKILOOM_API_TOKEN` 时需要）：`Authorization: Bearer <YOUR_TOKEN>` 或 `X-API-Key: <YOUR_TOKEN>`
- **JSON 请求体**：
  ```json
  {
    "headword": "ephemeral",
    "lang": "en",
    "context_hint": "阅读遇到的语境或原句",
    "notes": "可选个人备注",
    "source_url": "https://example.com/article"
  }
  ```
  - `lang` 可省略：包含平/片假名时自动归入 `ja`，其余归入 `runtime.default_lang`。
  - 亦支持 `Content-Type: text/plain` 直接发送词头或 `词头<TAB>语境`。
- **返回示例**：
  ```json
  {
    "status": "queued",
    "headword": "ephemeral",
    "lang": "en",
    "proposal_id": "550e8400-...",
    "imported_count": 1,
    "skipped_duplicate_count": 0,
    "pending_count": 5,
    "message": "已加入队列：ephemeral（待审 5 词）"
  }
  ```

### iOS 快捷指令（Shortcuts）30 秒配置

1. 打开「快捷指令」App，新建快捷指令，开启 **「在共享表单中显示」**（仅勾选「文本」）。
2. 添加操作 **「获取 URL 内容」**：
   - URL：`https://<你的域名>/api/intake/capture`
   - 方法：`POST`
   - 标头：
     - `Content-Type`: `application/json`
     - `Authorization`: `Bearer <你的口令>`（未设口令可不填）
   - 请求体（JSON）：
     - `headword`（文本）：设为 **「快捷指令输入」**
3. 添加操作 **「获取词典值」**，键名填 `message`，再接 **「显示通知」** 展示结果。
4. 此后在 Safari、Kindle、微信读书、PDF 阅读器中选中任意单词 → 共享 → 点击该快捷指令，1 秒即可完成云端入队与预热。

> 提示：你也可以直接在网页右上角 **设置抽屉 → 输出模式与随手投递 API** 一键复制当前实例对应的 `curl` 与 JSON 模板。
