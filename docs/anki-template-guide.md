# 自定义 Anki 模板接入与自动对齐指南

AnkiLoom **绝不强迫你放弃自己打磨多年的专属 Anki 模板**。你可以让 AnkiLoom **只接管核心 4–7 个字段**，其余个人字段（助记、截图、出处、笔记等）100% 保持原样；同时，V1.6 统一的 **`ModelSchemaResolver`** 让**桌面直推、实景预览和 `.apkg` 导出自动对齐你的真实笔记类型**，彻底告别导入后出现 `eng-xxxx` 克隆模板的问题。

> **术语对齐（避免输错 `--model`）**：
> 在 Anki 中，**牌组（Deck）**存放卡片，而 **笔记类型（Note Type，Anki 中文界面称「笔记模板」，AnkiConnect API 称 `model`）** 定义了该批卡片的**完整字段列表、所有卡片模板（Front/Back）和统一 CSS 样式**。
> 因此，`inspect-anki --model "..."` 和 `anki-schema --model "..."` 传入的都是 **Anki「工具 → 管理笔记模板」中的笔记类型名**（不是牌组名，也不是单张正反卡面名）。
>
> **偷懒入口**：如果你使用 Claude Code / Cursor / Antigravity 等本地 Coding Agent，可直接把 **[AI Agent 全自动配置手册](agent-setup-playbook.md)** 喂给它，由 Agent 自动读取你的 Anki 模板、访谈字段归属并完成配置与验收。

---

## 一、四类字段边界与防覆盖铁律

在配置自定义模板前，先把你 Anki 笔记类型里的所有字段归入以下 **4 个角色之一**，即可 100% 避免覆盖已有笔记或映射遗漏：

| 字段类型 | 写入 `fields`？ | 写入 `reloom_updatable_fields`？ | 写入 `editable_extra_fields`？ | 新建卡（CREATE） | 橙旗返工（RELOOM） | 工作台 UI 表现 | 典型字段示例 |
| :--- | :---: | :---: | :---: | :--- | :--- | :--- | :--- |
| **① 自动装配 & 允许返工字段** | ✅ 写 Jinja2 映射 | ✅ 加入白名单 | ❌ | 自动写入词典/TTS/审卡结果 | **允许更新**为最新审卡内容 | 中栏核心音标/词性/释义/例句区 | `IPA`、`WordAudio`、`POS`、`Meaning`、`Sentence`、`SentenceAudio` |
| **② 仅初次建卡初始化字段** | ✅ 写 Jinja2 映射 | ❌ **禁止加入** | ❌ | 写入初始值（词头/UID/进料列） | **严禁覆盖**，保持原卡内容 | 首字段/词头或透传列，返工不改写 | `Word`/`Expression`、`ID`（UID）、`SourceBook`（来自表格列） |
| **③ 中栏自维护可编辑字段** | ✅ 引用 `selected_fields.extra.<key>` | 按需选择（默认建议 ❌ 不加） | ✅ 声明输入框 | 写入中栏手写内容（或 `raw_row`/`context_hint` 兜底） | 未加白名单时**锁定只读防覆盖**；加入白名单时先反填旧卡原文再允许更新 | 中栏默认折叠的自定义文本框 | `Notes`（个人笔记）、`Etymology`（词源）、`Source`（出处） |
| **④ 用户完全私有字段** | ❌ **直接省略，严禁写 `""`** | ❌ **禁止加入** | ❌ | 自动留空（`.apkg` 亦按全字段补空） | **绝不触碰**，毫发无损 | 网页端零渲染 | `Mnemonic`（助记）、`Screenshot`（截图）、`Frequency`、`Level` |

```mermaid
flowchart LR
    subgraph Managed["① 自动装配 & 返工更新<br/>（fields + reloom_updatable_fields）"]
        M1["Reading / WordAudio / POS / Glossary / Example / ExampleAudio"]
    end
    subgraph InitOnly["② 仅初建卡初始化<br/>（仅 fields，不在白名单）"]
        I1["Expression（首字段）/ ID / SourceBook"]
    end
    subgraph ExtraEditable["③ 中栏自维护可编辑<br/>（fields + editable_extra_fields）"]
        E1["Notes / Etymology（是否允许返工由白名单独立控制）"]
    end
    subgraph Private["④ 用户完全私有<br/>（直接省略，切勿写空字符串）"]
        P1["Mnemonic / Screenshot / Level / Frequency"]
    end

    Managed -->|"CREATE: 写入<br/>RELOOM: 更新"| Anki["你的自定义 Anki Note"]
    InitOnly -->|"CREATE: 写入初始值<br/>RELOOM: 严禁覆盖"| Anki
    ExtraEditable -->|"CREATE: 写入手填值<br/>RELOOM: 按白名单守卫"| Anki
    Private -->|"CREATE: 自动留空<br/>RELOOM: 绝不触碰"| Anki
```

> **为什么私有字段严禁写成 `Level: ""`？**
> 留空字段直接从 `fields` 中**省略**即可：AnkiConnect 建卡会自动把未传字段留空，`.apkg` 导出也会按真实 Schema 补全所有字段顺序。写出无意义的 `Level: ""` 既容易让人误以为该字段已被接管，还存在被误加入 `reloom_updatable_fields` 的隐患（`uv run ankiloom doctor` 会提醒清理空映射，Re-loom 守卫也会跳过空白模板以防清空旧卡）。

---

## 二、`anki.mappings.<lang>` 全部配置项精确释义与易混项对比

| 配置项 | 必填 | 默认值 | 精确作用与易混项区分 |
| :--- | :---: | :--- | :--- |
| `anki.auto_provision` | 否 | `true` | 全局开关：为 `true` 时启动会自动创建缺失的牌组与 `AnkiLoom_Basic`。**接入自定义已有模板时务必改为 `false`**，防止模板名拼错时误建新模板 |
| `deck` | 是 | `AnkiLoom::<LANG>` | 目标牌组名（支持 `父牌组::子牌组` 层级），大小写必须与 Anki 一致 |
| `note_type` | 是 | `"AnkiLoom_Basic"` | 目标 **笔记类型（Note Type）** 名称（Anki「工具 → 管理笔记模板」中的名称），严格区分大小写 |
| `dedup_field` | 否 | `"Word"` | 对应笔记类型的**第 1 个字段**（Anki 底层用来判定 Note 是否重复的首字段；以 `inspect-anki` 输出的第 1 项为准） |
| `headword_field` | 否 | `null`（自动反推） | **与 `dedup_field` 的区别**：仅当第 1 个字段是 UID（如 `id: "{{ proposal.proposal_id }}"`）而非词头时，显式指明真正存词头的字段（如 `"lemma"`），供查重与 Re-loom 拉取词头使用 |
| `dedup_mode` | 否 | `"strict"` | 进料去重策略：`strict`（严防重复，Anki 离线 503 拦停）\| `warn`（允许一词多卡并在审卡页提示已有张数）\| `off`（完全关闭去重） |
| `allow_duplicate` | 否 | `null`（随 `dedup_mode`） | 显式透传给 AnkiConnect `addNote` 的 `allowDuplicate`；一般留空不填（`strict` 自动 `false`，`warn`/`off` 自动 `true`） |
| `tags` | 否 | `["ankiloom", "lang::<lang>"]` | 建卡自动附加的标签列表。**强烈建议保留 `lang::<lang>`**（如 `lang::en`），Re-loom 返工时依赖该标签识别语种 |
| `fields` | 是 | 11 字段默认映射 | `Anki字段名: "Jinja2 模板"` 字典。**只列需要 AnkiLoom 写入的字段（①②③类），私有字段（④类）直接省略，严禁写 `""`** |
| `reloom_updatable_fields` | 否 | 7 个核心装配字段 | **返工防覆盖白名单**：只有列在这里的字段才允许在橙旗返工（Re-loom）时被更新；②④类字段严禁加入 |
| `editable_extra_fields` | 否 | `[]` | 声明③类中栏手填扩展字段（`key`、`label`、`multiline`、`placeholder`、`anki_field`）；未配置时工作台零渲染；`key` 禁止用保留字 `reloom_original` |
| `schema_file` | 否 | `null` | **与 `preview` 的区别**：由 `uv run ankiloom anki-schema` 固化的真实 Anki 笔记类型完整 JSON（含精确 `model_id`、全字段顺序、卡面与 CSS），同时服务云端 `.apkg` 零克隆导出与实景预览 |
| `preview` | 否 | `null` | 仅覆盖网页右栏「Anki 实景预览」的自定义 HTML/CSS，**绝不用于真实 `.apkg` 导出**，防止导入时污染你的真实模板样式 |

---

## 三、统一模板解析优先级（`ModelSchemaResolver`）

`AnkiLoom_Basic` 始终使用内置 11 字段契约与固定 `model_id`（不探测 Anki）。对所有自定义 `note_type`，系统区分**预览**与**导出**两套安全优先级：

| 优先级 | 网页实景预览（`purpose=preview`） | `.apkg` 导出（`purpose=export`） |
| :--- | :--- | :--- |
| **1** | `mapping.preview`（配置了 `front`/`back`/`css` 时生效） | `mapping.schema_file`（精确 `model_id` + 全字段 + 真实卡面） |
| **2** | `mapping.schema_file` | AnkiConnect 实时拉取（非 `apkg` 模式且 Anki 在线，拉取后自动原子写入 `./data/anki_schema/<模板名>.json`） |
| **3** | AnkiConnect 实时拉取（同上，自动缓存到磁盘） | `./data/anki_schema/<模板名>.json` 本地自动缓存 |
| **4** | `./data/anki_schema/<模板名>.json` 本地缓存 | `mapping.preview` + 稳定哈希 ID（仅当拿不到任何真实来源时使用） |
| **5** | 字段感知回退模板（使用你真实的字段名，绝不套用 `{{Word}}`） | 字段感知回退模板 + 稳定哈希 ID |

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

## 四、可用的 Jinja2 模板变量与过滤器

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

## 五、4 步完成接入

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
        # Screenshot / MyMnemonic 等④类私有字段直接省略，绝不写 ""
      reloom_updatable_fields:
        - "Reading"
        - "WordAudio"
        - "POS"
        - "Glossary"
        - "Example"
        - "ExampleAudio"
      # 可选：在工作台中栏展开③类自维护笔记输入框（未配置时零渲染）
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
1. 运行 `uv run ankiloom doctor` 确认配置 Schema 校验全绿且无 `Mapping` 空字段告警。
2. 启动或热重载工作台，导入 1 个测试词，按 **`P`** 检查右栏「Anki 实景预览」是否还原真实卡面。
3. 推送至 Anki（或导出 `.apkg` 导入）确认字段与音频无误；给卡片打橙旗 `flag:2` 后在「更多 → 拉取返工旗标」试跑一次返工，确认私有字段毫发无损且自动摘旗。

---

## 六、让 AI 帮你生成映射（1-Shot 提示词模板）

先在终端运行下方命令获取你的精确 Anki 结构：

```bash
uv run ankiloom inspect-anki --model "你的笔记类型名" --json
```

然后把下面整段提示词（已内置四类字段规则与完整输入/输出样板）**按第 3 节的四分类清单填好你的需求**后发给任意 AI：

````markdown
你正在帮我为开源 Anki 制卡中台 **AnkiLoom** 编写 `config.local.yaml` 的 `anki.mappings.<lang>` 自定义模板映射配置。
请严格遵循下方的**硬规则**与 **1-Shot 输入→输出样板**，仅输出可直接粘贴使用的 YAML 代码块与不超过 5 条的简短核对说明（若有未明确归属的字段，请先向我确认或默认按④类私有字段省略）。

### 1. 硬规则（必须 100% 遵守）
1. 将 `anki.auto_provision` 设为 `false`，避免拼错自定义模板名时误创建新模板。
2. **所有字符串值统一使用英文双引号 `"..."`**（尤其 `"off"`、路径、模板表达式），避免 YAML 布尔值误解析。
3. 仅允许使用以下 Jinja2 变量与过滤器（严禁编造变量名）：
   - `selected_fields.headword`、`selected_fields.ipa`、`selected_fields.word_audio_uri | to_anki_sound`、`selected_fields.pos`、`selected_fields.definition`、`selected_fields.example_text`、`selected_fields.example_translation`、`selected_fields.example_audio_uri | to_anki_sound`、`selected_fields.extra.<key>`
   - `raw_row.<列名>`、`proposal.context_hint`、`proposal.proposal_id`、`proposal.lang`
   - 若例句原文与译文共用一个字段，按样板使用 `<br>` 条件拼接。
4. `deck`、`note_type`、`dedup_field`、`headword_field`、`fields` 键名与 `reloom_updatable_fields` 元素必须与 `inspect-anki --json` 输出**大小写 100% 一致**。
   - `dedup_field` 填 `default_dedup_field`（第 1 个字段）。
   - 如果第 1 个字段是 UID（如 `id` / `UUID` 映射到 `{{ proposal.proposal_id }}`），**必须**额外设置 `headword_field` 为真实词头字段（如 `"lemma"` / `"Word"`）。
5. **四类字段防覆盖与严禁空映射铁律**：
   - ① 自动装配 & 允许返工字段：写入 `fields` 且加入 `reloom_updatable_fields`；
   - ② 仅初建卡初始化字段（如词头、UID、进料透传列）：写入 `fields`，**严禁**加入 `reloom_updatable_fields`；
   - ③ 中栏自维护可编辑字段：在 `editable_extra_fields` 中声明（`key` 仅允许字母数字下划线且禁止使用保留名 `reloom_original`），在 `fields` 中引用 `selected_fields.extra.<key>`，是否加入 `reloom_updatable_fields` 严格按用户要求；
   - ④ 用户完全私有/留空字段：**直接从 `fields` 与 `reloom_updatable_fields` 中完全省略，严禁写成 `字段名: ""` 的空字符串映射！**

### 2. 1-Shot 输入 → 输出样板

#### 样板输入（`inspect-anki --model "MyVocabPro" --json`）：
```json
{
  "decks": ["Default", "MyMining::English"],
  "models": ["Basic", "MyVocabPro"],
  "selected_model": {
    "name": "MyVocabPro",
    "fields": ["id", "lemma", "ipa", "aud_w", "pos", "sense", "example", "aud_e", "notes", "level", "screenshot", "mnemonic"],
    "default_dedup_field": "id",
    "card_templates": ["Recognition"]
  }
}
```
样板需求：
- 语种 `en`，牌组 `MyMining::English`，支持一词多卡（`warn`）
- ① 自动填且允许返工：`ipa`、`aud_w`、`pos`、`sense`、`example`（合并例句原文与中文译文）、`aud_e`
- ② 仅建卡写一次、返工不改：`id`（自动生成 UID）、`lemma`（词头）
- ③ 中栏手写自维护：`notes`（默认带入 `context_hint`，返工不覆盖）
- ④ 完全私有/暂不需要：`level`、`screenshot`、`mnemonic`（完全省略不写）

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

### 3. 我的信息（请逐项填写，写得越明确 AI 越准确）
- **目标语种**：`en`（或 `ja` 等）
- **目标牌组名**：（从 `decks` 中原样复制）
- **去重策略**：`strict`（严防重复，默认）或 `warn`（允许一词多卡并提示）
- **`inspect-anki --model "..." --json` 输出**：
```json
（粘贴命令输出）
```
- **我的四类字段归属需求**：
  - ① **自动装配 & 允许橙旗返工更新的字段**（音标/单词音/词性/释义/例句/译文/例句音分别对应哪个字段？例句与译文是否合并？）：（填写）
  - ② **仅初次建卡写入、返工禁止覆盖的字段**（如词头、UID、表格透传列）：（填写）
  - ③ **希望在工作台中栏可手写编辑的自维护字段**（及是否允许返工更新）：（无则填「无」）
  - ④ **完全私有 / 暂不使用的字段（让 AI 直接省略不写）**：（填写，或写「其余未提及字段一律视为私有省略」）
````

拿到 AI 返回的 YAML 后，替换 `config.local.yaml` 中的 `anki.auto_provision` 与 `anki.mappings.<lang>` 区块，运行 `uv run ankiloom doctor` 验证无报错、无 `Mapping` 告警即可生效；若准备部署到云端/Docker，再补跑一次 `uv run ankiloom anki-schema` 固化真实模板 Schema。
