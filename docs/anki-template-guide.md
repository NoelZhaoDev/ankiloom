# 自定义 Anki 模板接入与自动对齐指南

AnkiLoom **绝不强迫你放弃自己打磨多年的专属 Anki 模板**。你可以让 AnkiLoom **只接管核心 4–7 个字段**，其余个人字段（助记、截图、出处、笔记等）100% 保持原样；同时，V1.6 统一的 **`ModelSchemaResolver`** 让**桌面直推、实景预览和 `.apkg` 导出自动对齐你的真实笔记类型**，彻底告别导入后出现 `eng-xxxx` 克隆模板的问题。

---

## 一、三类字段边界与防覆盖铁律

```mermaid
flowchart LR
    subgraph Managed["1. AnkiLoom 全权接管字段<br/>（在 fields 且在 reloom_updatable_fields）"]
        M1["如：Reading / WordAudio / POS / Glossary / Example / ExampleAudio"]
    end
    subgraph InitOnly["2. 仅建卡初始化字段<br/>（在 fields，但不在 reloom_updatable_fields）"]
        I1["如：Expression（首字段）/ Notes / SourceBook"]
    end
    subgraph Private["3. 用户完全私有字段<br/>（既不在 fields，也不在 reloom_updatable_fields）"]
        P1["如：Mnemonic / Screenshot / GrammarNotes / Frequency"]
    end

    Managed -->|"新卡 CREATE: 写入<br/>返工 RELOOM: 更新"| Anki["你的自定义 Anki Note"]
    InitOnly -->|"新卡 CREATE: 写入初始值<br/>返工 RELOOM: 严禁覆盖"| Anki
    Private -->|"新卡 CREATE: 保持留空<br/>返工 RELOOM: 绝不触碰"| Anki
```

- **自动对齐零克隆**：即使你只在 `fields` 中映射了 10 个字段里的 6 个，通过 `ModelSchemaResolver` 获取真实模板 Schema 后，导出 `.apkg` 仍会按真实 Anki 完整 10 字段顺序与精确 `model_id` 打包（未映射字段留空），导入手机/桌面 Anki 时完美并入原笔记类型。

---

## 二、统一模板解析优先级（`ModelSchemaResolver`）

`AnkiLoom_Basic` 始终使用内置 11 字段契约与固定 `model_id`（不探测 Anki）。对所有自定义 `note_type`，系统区分**预览**与**导出**两套安全优先级：

| 优先级 | 网页实景预览（`purpose=preview`） | `.apkg` 导出（`purpose=export`） |
| :--- | :--- | :--- |
| **1** | `mapping.preview`（配置了 `front`/`back`/`css` 时生效） | `mapping.schema_file`（精确 `model_id` + 全字段 + 真实卡面） |
| **2** | `mapping.schema_file` | AnkiConnect 实时拉取（非 `apkg` 模式且 Anki 在线，拉取后自动原子写入 `./data/anki_schema/<模板名>.json`） |
| **3** | AnkiConnect 实时拉取（同上，自动缓存到磁盘） | `./data/anki_schema/<模板名>.json` 本地自动缓存 |
| **4** | `./data/anki_schema/<模板名>.json` 本地缓存 | `mapping.preview` + 稳定哈希 ID（仅当拿不到任何真实来源时使用） |
| **5** | 字段感知回退模板（使用你真实的字段名，绝不套用 `{{Word}}`） | 字段感知回退模板 + 稳定哈希 ID |

> **防覆盖设计**：只要拿到了真实 `model_id`（来自 `schema_file`、实时拉取或本地缓存），`.apkg` 导出**绝不混用简化的 `mapping.preview` 卡面**，防止导入 Anki 时覆盖你原来的卡面样式。

### 桌面 vs 云端的零配置最佳实践
- **桌面（或桌面 + 手机 `hybrid`）**：**零额外步骤**。只要桌面 Anki 曾在线过一次，AnkiLoom 就会自动把真实模板缓存到 `./data/anki_schema/<模板名>.json`；之后即使关掉 Anki 离线导出 `.apkg` 或看实景预览，也能自动命中缓存。
- **独立云端 / VPS / NAS**：在桌面连着 Anki 时运行一次固化命令：
  ```bash
  uv run ankiloom anki-schema --lang en
  ```
  把生成的 `./data/anki_schema/<模板名>.json` 随 `./data/` 一并同步到云端即可（`config.local.yaml` 中的 `schema_file` 已由命令自动保注释写回）。

---

## 三、可用的 Jinja2 模板变量与过滤器

### 1. `selected_fields`
| 变量 | 说明 |
| :--- | :--- |
| `selected_fields.headword` | 词头 |
| `selected_fields.ipa` | 音标 / 假名音调 |
| `selected_fields.word_audio_uri` | 单词发音 URI（**配合 `\| to_anki_sound` 使用**） |
| `selected_fields.pos` | 独立词性字段（模板引用此变量时，前端会自动默认关闭释义中的词性前缀避免重复） |
| `selected_fields.definition` | 审定后的释义 |
| `selected_fields.example_text` | 例句原文 |
| `selected_fields.example_translation` | 例句译文 |
| `selected_fields.example_audio_uri` | 例句发音 URI（**配合 `\| to_anki_sound` 使用**） |
| `selected_fields.extra.<key>` | 通过 `editable_extra_fields` 声明的用户自维护字段（如 `notes`、`etymology`） |

### 2. `raw_row` 与 `proposal`
- `raw_row.<任意列名>`：导入 `.xlsx`/`.csv` 或 `/api/intake/capture` 透传的自定义列（如 `raw_row.book`、`raw_row.notes`）。
- `proposal.context_hint`：进料语境提示；`proposal.proposal_id`：唯一提案 ID（适合首字段为 UID 的模板）；`proposal.lang`：语种代码。

### 3. 合并例句与译文小技巧
```yaml
Example: "{{ selected_fields.example_text }}{% if selected_fields.example_translation %}<br>{{ selected_fields.example_translation }}{% endif %}"
```
Re-loom 拉取返工时，AnkiLoom 会自动识别该模板分隔符把原文与译文拆回独立编辑框，不会造成重复叠加。

---

## 四、4 步完成接入

### Step 1：查看精确牌组名与字段名
```bash
uv run ankiloom inspect-anki
uv run ankiloom inspect-anki --model "MyVocabPro"
```

### Step 2：在 `config.local.yaml` 中关闭 `auto_provision` 并配置映射
```yaml
anki:
  delivery_mode: "hybrid"
  auto_provision: false                         # 防止拼错自定义模板名时误建新模板
  mappings:
    en:
      deck: "MyMining::English"
      note_type: "MyVocabPro"
      dedup_field: "Expression"                 # 若首字段为 UID（如 ID），请额外设置 headword_field: "Expression"
      dedup_mode: "strict"                      # strict | warn（允许一词多卡）| off
      tags: ["ankiloom", "lang::en"]
      fields:
        Expression: "{{ selected_fields.headword }}"
        Reading: "{{ selected_fields.ipa }}"
        WordAudio: "{{ selected_fields.word_audio_uri | to_anki_sound }}"
        POS: "{{ selected_fields.pos }}"
        Glossary: "{{ selected_fields.definition }}"
        Example: "{{ selected_fields.example_text }}{% if selected_fields.example_translation %}<br>{{ selected_fields.example_translation }}{% endif %}"
        ExampleAudio: "{{ selected_fields.example_audio_uri | to_anki_sound }}"
        Notes: "{{ selected_fields.extra.notes or raw_row.notes or proposal.context_hint or '' }}"
        # Screenshot / MyMnemonic 等私有字段留空不写，AnkiLoom 永不触碰
      reloom_updatable_fields:
        - "Reading"
        - "WordAudio"
        - "POS"
        - "Glossary"
        - "Example"
        - "ExampleAudio"
      # 可选：在工作台中栏展开自维护笔记输入框（未配置时零渲染）
      editable_extra_fields:
        - key: "notes"
          label: "个人笔记 / Notes"
          multiline: true
          placeholder: "记录语境、出处或助记..."
          anki_field: "Notes"
```

### Step 3：（云端/离线部署可选）固化真实模板 Schema
```bash
uv run ankiloom anki-schema --lang en
```

### Step 4：预览与验证
1. 启动或热重载工作台，导入 1 个测试词，按 **`P`** 检查右栏「Anki 实景预览」是否还原真实卡面。
2. 推送至 Anki（或导出 `.apkg` 导入）确认字段与音频无误；给卡片打橙旗 `flag:2` 后在「更多 → 拉取返工旗标」试跑一次返工，确认私有字段毫发无损且自动摘旗。

---

## 五、让 AI 帮你生成映射（提示词模板）

把 `uv run ankiloom inspect-anki --model "你的模板名" --json` 的输出附在下面即可：

````markdown
请帮我编写 AnkiLoom `config.local.yaml` 的 `anki.mappings.<lang>` 配置，仅接管核心字段并保护私有字段。

### 硬规则
1. 设置 `anki.auto_provision: false`。
2. 仅使用：`selected_fields.headword` / `ipa` / `word_audio_uri` / `pos` / `definition` / `example_text` / `example_translation` / `example_audio_uri` / `extra.<key>`、`raw_row.<列名>`、`proposal.context_hint`、`proposal.proposal_id`；音频字段必须加 `| to_anki_sound`。
3. 所有字段名、`deck`、`note_type` 大小写与 `inspect-anki` 输出 100% 一致；若首字段是 UID，设置 `headword_field` 为真实词头字段。
4. 私有字段禁止写入 `fields` 和 `reloom_updatable_fields`；仅初始化字段禁止写入 `reloom_updatable_fields`。

### 我的信息
- 目标语种：`en`
- 目标牌组名：（填写）
- `inspect-anki --json` 输出：（粘贴）
- 希望接管的字段与必须保护的私有字段：（说明）
````
