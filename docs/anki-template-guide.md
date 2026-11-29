# 自定义 Anki 模板接入与自动对齐指南

AnkiLoom **绝不强迫你放弃自己打磨多年的专属 Anki 模板**。你可以让 AnkiLoom **只接管核心 4–7 个字段**，其余个人字段（助记、截图、出处、笔记等）100% 保持原样；同时，V1.6 统一的 **`ModelSchemaResolver`** 让**桌面直推、实景预览和 `.apkg` 导出自动对齐你的真实笔记类型**，彻底告别导入后出现 `eng-xxxx` 克隆模板的问题。

> **术语对齐（避免输错 `--model`）**：
> 在 Anki 中，**牌组（Deck）**存放卡片，而 **笔记类型（Note Type，Anki 中文界面称「笔记模板」，AnkiConnect API 称 `model`）** 定义了该批卡片的**完整字段列表、所有卡片模板（Front/Back）和统一 CSS 样式**。
> 因此，`inspect-anki --model "..."` 和 `anki-schema --model "..."` 传入的都是 **Anki「工具 → 管理笔记模板」中的笔记类型名**（不是牌组名，也不是单张正反卡面名）。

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

- **自动对齐零克隆**：即使你只在 `fields` 中映射了 10 个字段里的 6 个，通过 `ModelSchemaResolver` 获取真实模板 Schema 后，导出 `.apkg` 仍会按真实 Anki 完整 10 字段顺序与精确 `model_id` 打包（未映射字段留空），导入手机/桌面 Anki 时完美并入原笔记类型，不会修改你的卡面样式。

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

### 桌面 vs 云端的最佳实践（彻底搞懂 `anki-schema` 参数）

- **桌面（或桌面 + 手机 `hybrid`）**：**零额外步骤**。只要桌面 Anki 曾在线过一次，AnkiLoom 就会自动把真实模板缓存到 `./data/anki_schema/<模板名>.json`；之后即使关掉 Anki 离线导出 `.apkg` 或看实景预览，也能自动命中缓存。
- **独立云端 / VPS / NAS（无法直连本机 Anki）**：在桌面开着 Anki 运行一次 `anki-schema` 固化命令，把生成的 `./data/anki_schema/<模板名>.json` 随 `./data/` 一并同步到云端即可：

```bash
# 1. 最常用：省略 --lang 时自动使用 runtime.default_lang（默认 en），
#    读取 config.local.yaml 中 anki.mappings.en.note_type 导出并回写 schema_file
uv run ankiloom anki-schema

# 2. 为其他语种映射（如 ja）固化：--lang 决定「从哪个语种读 note_type」以及「写回哪个语种的 schema_file」
uv run ankiloom anki-schema --lang ja

# 3. 显式指定要导出的 Anki 笔记类型（Note Type），不依赖配置中的 note_type：
uv run ankiloom anki-schema --lang en --model "MyVocabPro"

# 4. 只想导出 schema JSON 文件查看，不想改写 config.local.yaml：
uv run ankiloom anki-schema --model "MyVocabPro" --no-save
```

> **常见疑问速答**：
> - **`--lang en` 能不能去掉？** 能。当 `runtime.default_lang` 就是 `en` 时，`uv run ankiloom anki-schema` 与 `uv run ankiloom anki-schema --lang en` 完全等价；只有处理非默认语种（如 `ja`）时才必须传 `--lang ja`。
> - **没传 `--model` 时导出的是哪一个模板？** 自动读取 `config.local.yaml` 中 `anki.mappings.<lang>.note_type` 对应的笔记类型（终端第一行会明确打印解析结果）。请先在 Step 2 填好 `note_type` 再运行；若仍为内置 `AnkiLoom_Basic`，命令会提醒你内置模板无需固化。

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

### Step 1：查看精确牌组名、笔记类型名与字段名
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
# 已在 Step 2 填好 note_type 后，直接运行（日语等非默认语种加 --lang ja）：
uv run ankiloom anki-schema
```

### Step 4：预览与验证
1. 运行 `uv run ankiloom doctor` 确认配置 Schema 校验全绿。
2. 启动或热重载工作台，导入 1 个测试词，按 **`P`** 检查右栏「Anki 实景预览」是否还原真实卡面。
3. 推送至 Anki（或导出 `.apkg` 导入）确认字段与音频无误；给卡片打橙旗 `flag:2` 后在「更多 → 拉取返工旗标」试跑一次返工，确认私有字段毫发无损且自动摘旗。

---

## 五、让 AI 帮你生成映射（1-Shot 提示词模板）

先在终端运行下方命令获取你的精确 Anki 结构：

```bash
uv run ankiloom inspect-anki --model "你的笔记类型名" --json
```

然后把下面整段提示词（已内置完整输入/输出样板）填好末尾的「我的信息」后发给任意 AI：

````markdown
你正在帮我为开源 Anki 制卡中台 **AnkiLoom** 编写 `config.local.yaml` 的 `anki.mappings.<lang>` 自定义模板映射配置。
请严格遵循下方的**硬规则**与 **1-Shot 输入→输出样板**，仅输出可直接粘贴使用的 YAML 代码块与不超过 5 条的简短核对说明。

### 1. 硬规则（必须 100% 遵守）
1. 将 `anki.auto_provision` 设为 `false`，避免拼错自定义模板名时误创建新模板。
2. **所有字符串值统一使用英文双引号 `"..."`**（尤其 `"off"`、路径、模板表达式），避免 YAML 布尔值误解析。
3. 仅允许使用以下 Jinja2 变量与过滤器（严禁编造变量名）：
   - `selected_fields.headword`、`selected_fields.ipa`、`selected_fields.word_audio_uri | to_anki_sound`、`selected_fields.pos`、`selected_fields.definition`、`selected_fields.example_text`、`selected_fields.example_translation`、`selected_fields.example_audio_uri | to_anki_sound`、`selected_fields.extra.<key>`
   - `raw_row.<列名>`、`proposal.context_hint`、`proposal.proposal_id`、`proposal.lang`
   - 若例句原文与译文共用一个字段，按样板使用 `<br>` 条件拼接。
4. `deck`、`note_type`、`dedup_field`、`headword_field`、`fields` 键名与 `reloom_updatable_fields` 元素必须与 `inspect-anki --json` 输出**大小写 100% 一致**。
   - `dedup_field` 默认填 `default_dedup_field`（即第 1 个字段）。
   - 如果第 1 个字段是 UID（如 `id` / `UUID` 映射到 `{{ proposal.proposal_id }}`），**必须**额外设置 `headword_field` 为真实词头字段（如 `"lemma"` / `"Word"`）。
5. **防覆盖边界**：
   - 私有字段（如助记、截图、语法笔记、词频）**严禁**出现在 `fields` 和 `reloom_updatable_fields` 中；
   - 仅建卡初始化的字段（如首字段词头/UID、默认笔记）**严禁**出现在 `reloom_updatable_fields` 中。
6. 若用户希望在审卡中栏编辑自维护字段（如个人笔记、出处），在 `editable_extra_fields` 中声明（`key` 仅允许字母数字下划线且禁止使用保留名 `reloom_original`），并在对应 `fields` 中引用 `selected_fields.extra.<key>`。

### 2. 1-Shot 输入 → 输出样板

#### 样板输入（`inspect-anki --model "MyVocabPro" --json`）：
```json
{
  "decks": ["Default", "MyMining::English"],
  "models": ["Basic", "MyVocabPro"],
  "selected_model": {
    "name": "MyVocabPro",
    "fields": ["id", "lemma", "ipa", "aud_w", "pos", "sense", "example", "aud_e", "notes", "screenshot", "mnemonic"],
    "default_dedup_field": "id",
    "card_templates": ["Recognition"]
  }
}
```
样板需求：语种 `en`，牌组 `MyMining::English`，支持一词多卡（`warn`），`example` 合并例句与译文，`notes` 希望在中栏可编辑且返工不覆盖，`screenshot` 与 `mnemonic` 为完全私有字段。

#### 样板输出 YAML：
```yaml
anki:
  auto_provision: false
  mappings:
    en:
      deck: "MyMining::English"
      note_type: "MyVocabPro"
      dedup_field: "id"
      headword_field: "lemma"
      dedup_mode: "warn"
      tags: ["ankiloom", "lang::en"]
      fields:
        id: "{{ proposal.proposal_id }}"
        lemma: "{{ selected_fields.headword }}"
        ipa: "{{ selected_fields.ipa }}"
        aud_w: "{{ selected_fields.word_audio_uri | to_anki_sound }}"
        pos: "{{ selected_fields.pos }}"
        sense: "{{ selected_fields.definition }}"
        example: "{{ selected_fields.example_text }}{% if selected_fields.example_translation %}<br>{{ selected_fields.example_translation }}{% endif %}"
        aud_e: "{{ selected_fields.example_audio_uri | to_anki_sound }}"
        notes: "{{ selected_fields.extra.notes or raw_row.notes or proposal.context_hint or '' }}"
      reloom_updatable_fields:
        - "ipa"
        - "aud_w"
        - "pos"
        - "sense"
        - "example"
        - "aud_e"
      editable_extra_fields:
        - key: "notes"
          label: "个人笔记 / Notes"
          multiline: true
          placeholder: "记录语境、出处或助记..."
          anki_field: "notes"
```

### 3. 我的信息（请基于以下信息生成）
- 目标语种：`en`（或 `ja` 等）
- 目标牌组名：（从 `decks` 中挑选并原样填写）
- 去重策略：`strict`（默认严防重复）或 `warn`（允许一词多卡并提示）
- `inspect-anki --model "..." --json` 输出：
```json
（粘贴命令输出）
```
- 希望接管的字段、需在中栏编辑的自维护字段、以及必须保护的私有字段：（简要说明）
````

拿到 AI 返回的 YAML 后，替换 `config.local.yaml` 中的 `anki.auto_provision` 与 `anki.mappings.<lang>` 区块，运行 `uv run ankiloom doctor` 验证无报错即可生效；若准备部署到云端/Docker，再补跑一次 `uv run ankiloom anki-schema` 固化真实模板 Schema。
