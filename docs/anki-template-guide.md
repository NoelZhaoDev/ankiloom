# 自定义 Anki 模板局部接管指南

很多深度 Anki 用户早已打磨出自己的专属笔记类型（例如包含 10–15 个字段：词头、音标、发音、释义、例句、例句音、剧照截图、出处书名、词源助记、语法笔记、词频等）。

AnkiLoom **绝不强迫你放弃自己的模板**。你完全可以让 AnkiLoom **只接管其中最繁琐的 4–6 个核心制卡字段**，其余个人字段由你继续在 Anki 或其他工具中自由维护。

---

## 一、核心原理：三类字段边界与防覆盖铁律

AnkiLoom 对 Anki 字段的管理严格划分为三个互不越界的层级：

```mermaid
flowchart LR
    subgraph Managed["1. AnkiLoom 全权接管字段<br/>（在 fields 且在 reloom_updatable_fields）"]
        M1["例如：Reading / Audio / Glossary / Sentence / SentenceAudio"]
    end
    subgraph InitOnly["2. 仅建卡初始化字段<br/>（在 fields，但不在 reloom_updatable_fields）"]
        I1["例如：Expression（首字段）/ Notes（进料语境提示）"]
    end
    subgraph Private["3. 用户完全私有字段<br/>（既不在 fields，也不在 reloom_updatable_fields）"]
        P1["例如：Mnemonic / Screenshot / SourceBook / Grammar / Frequency"]
    end

    Managed -->|"新卡 CREATE: 写入<br/>返工 RELOOM: 更新"| Anki["你的自定义 Anki Note"]
    InitOnly -->|"新卡 CREATE: 写入初始值<br/>返工 RELOOM: 严禁覆盖"| Anki
    Private -->|"新卡 CREATE: 保持留空<br/>返工 RELOOM: 绝不触碰"| Anki
```

- **新词入库（`CREATE` / `addNote`）**：AnkiConnect 只会填充你在 `anki.mappings.<lang>.fields` 中声明的字段，你模板里的其他字段默认保持空白，不会报错。
- **旧卡返工（`RELOOM` / `updateNoteFields`）**：
  1. 拉取带 `flag:2` 橙旗的旧卡时，系统会根据你的 `fields` 映射关系自动反推出对应字段名，把原卡已有音标、释义、例句预填回工作台；
  2. 推送更新时，后端严格按 **`reloom_updatable_fields` 白名单**过滤，**任何未列入白名单的字段都不会被发送给 Anki**，100% 杜绝误删你的手写笔记、助记或截图。

---

## 二、可用的 Jinja2 模板变量与过滤器

`anki.mappings.<lang>.fields` 中的每个值都是沙箱化的 Jinja2 模板字符串，可用上下文如下：

### 1. `selected_fields`（工作台审定后的核心制卡字段）
| 变量 | 类型 | 说明 |
| :--- | :--- | :--- |
| `selected_fields.headword` | `string` | 词头（如 `serendipity`） |
| `selected_fields.ipa` | `string` | 选中的音标 / 假名音调（如 `/ˌser.ənˈdɪp.ə.ti/`） |
| `selected_fields.word_audio_uri` | `string \| null` | 单词发音虚拟 URI，**必须配合 `\| to_anki_sound` 过滤器使用** |
| `selected_fields.definition` | `string` | 审定微调后的释义文本 |
| `selected_fields.example_text` | `string` | 选中的例句原文 |
| `selected_fields.example_translation` | `string` | 选中的例句译文 |
| `selected_fields.example_audio_uri` | `string \| null` | 例句发音虚拟 URI，**必须配合 `\| to_anki_sound` 过滤器使用** |
| `selected_fields.extra` | `dict` | 预留扩展字典 |

### 2. `raw_row` 与 `proposal`（进料透传上下文）
| 变量 | 说明 |
| :--- | :--- |
| `raw_row.<任意列名>` | 导入 `.xlsx` / `.csv` 时，除 `headword`/`lang`/`context_hint` 之外的**任意自定义列**（例如表格里有 `book`、`chapter`、`notes` 列，可直接写 `{{ raw_row.book or '' }}`） |
| `proposal.context_hint` | 进料时的语境提示（包括 `.xlsx` 的 `context_hint` 列或纯文本粘贴的 `Tab` 后半段） |
| `proposal.lang` | 当前词条语种代码（如 `en`、`ja`） |

### 3. 内置过滤器：`to_anki_sound`
- 写法：`{{ selected_fields.word_audio_uri | to_anki_sound }}`
- 作用：推送阶段将已上传至 Anki 媒体库的音频渲染为标准 `[sound:ankiloom_mdd_xxxxxxxxxxxx.mp3]`；若当前词无音频则自动渲染为空字符串 `""`，绝不残留脏标记。
- **合并多字段小技巧**：如果你的自定义模板把「例句」和「例句译文」放在同一个字段里，可以直接用 Jinja2 拼装：
  ```yaml
  Sentence: "{{ selected_fields.example_text }}{% if selected_fields.example_translation %}<br><small>{{ selected_fields.example_translation }}</small>{% endif %}"
  ```

---

## 三、5 步接入你的自定义 Anki 模板

### Step 1：只读查看本机 Anki 的精确牌组名与字段名
确保桌面端 Anki 已打开，运行诊断命令（区分大小写，零猜测；**模板名若含空格、括号或中文，务必用英文双引号 `"..."` 包裹**）：

```bash
# 先列出全部牌组与笔记类型名
uv run ankiloom inspect-anki

# 查看目标笔记类型的精确字段顺序与卡片模板名
uv run ankiloom inspect-anki --model "你的笔记类型名"
```

输出示例：
```text
AnkiConnect v6 (http://127.0.0.1:8765)
Decks (3): Default, MyMining::English, MyMining::Japanese
Note Types (2): Basic, MyVocabPro

Note Type: MyVocabPro
  Card Templates: Recognition, Listening
  Fields (10):
    1. Expression  <-- first field (recommended dedup_field)
    2. Reading
    3. WordAudio
    4. Glossary
    5. Example
    6. ExampleAudio
    7. Screenshot
    8. SourceBook
    9. MyMnemonic
    10. GrammarNotes
```

### Step 2：将 `anki.auto_provision` 设为 `false`
对于已经手动建好的自定义模板，强烈建议在 `config.local.yaml` 中关闭自动建模板：
```yaml
anki:
  auto_provision: false
```
这样可以防止万一拼错了 `note_type` 大小写时，AnkiLoom 误创建一个名为拼写错误值的新模板。

### Step 3：只映射要交给 AnkiLoom 的核心字段
从上面的 10 个字段中，假设你**只想让 AnkiLoom 接管前 6 个字段**，并把 `Screenshot` / `SourceBook` / `MyMnemonic` / `GrammarNotes` 留给自己维护（仅建卡时可选把 Excel 的 `book` 列顺手填进 `SourceBook`）：

```yaml
anki:
  connect_url: "http://127.0.0.1:8765"
  api_version: 6
  timeout_sec: 3.0
  reloom_flag: 2
  auto_provision: false
  mappings:
    en:
      deck: "MyMining::English"
      note_type: "MyVocabPro"
      dedup_field: "Expression"                  # 必须与 Anki 首字段（或去重字段）完全一致
      tags: ["ankiloom", "lang::en"]             # 建议保留 lang::<语种> 标签以便 Re-loom 识别语种
      fields:
        Expression: "{{ selected_fields.headword }}"
        Reading: "{{ selected_fields.ipa }}"
        WordAudio: "{{ selected_fields.word_audio_uri | to_anki_sound }}"
        Glossary: "{{ selected_fields.definition }}"
        Example: "{{ selected_fields.example_text }}{% if selected_fields.example_translation %}<br>{{ selected_fields.example_translation }}{% endif %}"
        ExampleAudio: "{{ selected_fields.example_audio_uri | to_anki_sound }}"
        # 可选：仅建卡时透传 Excel 的 book 列或 context_hint；不放入白名单，返工时绝不覆盖
        SourceBook: "{{ raw_row.book or proposal.context_hint or '' }}"
        # 注意：Screenshot / MyMnemonic / GrammarNotes 完全不写，AnkiLoom 永不触碰！
      reloom_updatable_fields:
        # 仅允许 Re-loom 返工时刷新以下 5 个装配字段（严禁加入 SourceBook / MyMnemonic 等！）
        - "Reading"
        - "WordAudio"
        - "Glossary"
        - "Example"
        - "ExampleAudio"
```

### Step 4：启用自定义模板的 Anki 实景预览
右栏 **「Anki 实景预览」** 会按以下三级策略自动渲染你的真实卡片样式，无需额外配置：
1. **显式配置优先**：如果你在 `anki.mappings.<lang>.preview` 中指定了模板文件（用于离线预览或锁定某张子卡片），优先使用你的配置：
   ```yaml
   preview:
     card_name: "Recognition"
     front_file: "./my_templates/front.html"
     back_file: "./my_templates/back.html"
     css_file: "./my_templates/style.css"
   ```
2. **自动拉取真实 Anki 模板**：未配置 `preview` 且 `note_type != "AnkiLoom_Basic"` 时，只要桌面端 Anki 在线，工作台会自动通过 AnkiConnect 拉取该笔记类型的真实正反面 HTML 与 CSS（默认取第一张卡片模板，也可仅配置 `preview: { card_name: "Listening" }` 指定预览哪张卡）。
3. **内置兜底**：Anki 离线且未配置本地预览文件时，优雅回退至内置 `AnkiLoom_Basic` 预览样式。

### Step 5：验证推送与 Re-loom 保护
1. 在网页端右上角设置抽屉保存并热重载（或重启 `ankiloom serve`）。
2. 导入 1 个测试词，观察右栏「Anki 实景预览」是否按你的自定义模板正确显示字段。
3. 推送到 Anki 后，打开 Anki 浏览器确认：目标牌组、字段内容、音频播放正常；在 `MyMnemonic` 随便写一句笔记并打上**橙旗（`flag:2`）**，回到工作台点击 **「拉取返工旗标」** 换一条例句再推送，确认 `Example` 已更新且 `MyMnemonic` 毫发无损、橙旗已自动摘除。

---

## 四、让 AI 帮你生成自定义 Anki 映射（可直接复制提示词）

把 `uv run ankiloom inspect-anki --model "你的笔记类型名" --json` 的输出与下面提示词发给任意 AI 即可零拼写错误生成配置：

````markdown
请帮我为 AnkiLoom 编写 `config.local.yaml` 中的 `anki.mappings.<lang>` 配置，让我已有的自定义 Anki 模板只把核心字段交给 AnkiLoom 管理，保护其余个人字段不被覆盖。

### 硬规则
1. 必须设置 `anki.auto_provision: false`。
2. 仅允许使用以下 Jinja2 上下文变量与过滤器：
   - `selected_fields.headword` / `ipa` / `word_audio_uri` / `definition` / `example_text` / `example_translation` / `example_audio_uri`
   - `raw_row.<自定义列名>`、`proposal.context_hint`
   - 音频字段必须使用 `| to_anki_sound` 过滤器（例如 `{{ selected_fields.word_audio_uri | to_anki_sound }}`）
3. 所有字段名、`deck`、`note_type` 必须与下方 `inspect-anki` 输出的大小写 100% 一致；`dedup_field` 默认取模板第 1 个字段。
4. 用户标明“私有/不接管”的字段**不要**出现在 `fields` 和 `reloom_updatable_fields` 中；标明“仅建卡初始化”的字段只放 `fields`，**严禁**放入 `reloom_updatable_fields`。
5. 建议在 `tags` 中保留 `lang::<语种>` 以便 Re-loom 自动识别语种。

### 输出模板（请严格按此结构输出一段完整 YAML）
```yaml
anki:
  auto_provision: false
  mappings:
    <lang>:
      deck: "<精确牌组名>"
      note_type: "<精确笔记类型名>"
      dedup_field: "<模板首字段名>"
      tags: ["ankiloom", "lang::<lang>"]
      fields:
        # 仅列出需要由 AnkiLoom 写入的字段
        <WordField>: "{{ selected_fields.headword }}"
      reloom_updatable_fields:
        # 仅列出允许 Re-loom 返工覆盖的字段（严禁包含手写笔记/助记/截图等私有字段）
        - "<FieldA>"
```

### 我的信息
- 目标语种：`en`（或 `ja` 等）
- 目标牌组名：（填你的牌组名）
- `uv run ankiloom inspect-anki --model "..." --json` 输出：
  （粘贴在这里）
- 我希望 AnkiLoom 接管的字段：（例如：只接管 Expression、Reading、WordAudio、Glossary、Example、ExampleAudio；Screenshot 和 MyMnemonic 绝对不要碰）
````
